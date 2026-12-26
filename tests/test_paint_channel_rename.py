# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Renaming a material channel renames its group sockets and keeps their links.

The real name-update callback runs against a fake group interface whose sockets
come from the real channel IO builder. A socket the callback misses keeps the
old name, and the next structural channel change replaces it with an unlinked one.
"""

import sys
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

# The paint package imports these; the root conftest does not stub them.
for _name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

from mixar.modules.paint.core.layer import channel_io  # noqa: E402
from mixar.modules.paint.ui.properties import properties_helper  # noqa: E402


class _Socket:
    def __init__(self, name, in_out):
        self.name = name
        self.in_out = in_out
        self.linked = False

    def as_pointer(self):
        return id(self)


class _Interface:
    def __init__(self):
        self.items_tree = []

    def new_socket(self, name, description="", in_out="INPUT", socket_type=""):
        socket = _Socket(name, in_out)
        self.items_tree.append(socket)
        return socket

    def remove(self, socket):
        self.items_tree.remove(socket)

    def move(self, socket, index):
        self.items_tree.remove(socket)
        self.items_tree.insert(index, socket)


def _channel(tree, name, channel_type="RGB", **options):
    return NS(**{"name": name, "original_name": name, "type": channel_type, "io_index": -1,
                 "enable_alpha": False, "enable_subdiv_setup": False, "backface_mode": "BOTH",
                 "end_backface": "", "ori_max_height_value": 0.1, "id_data": tree, **options})


def _rebuild_sockets(tree):
    """What any structural channel change does to the group interface."""
    inputs, outputs = [], []
    input_index = output_index = 0
    for channel in tree.mp.channels:
        input_index, output_index = channel_io._create_channel_input_output(
            tree, channel, inputs, outputs, input_index, output_index)
        input_index, output_index = channel_io._setup_alpha_io(
            tree, channel, inputs, outputs, input_index, output_index)
        input_index, output_index = channel_io._setup_displacement_io(
            tree, channel, None, inputs, outputs, input_index, output_index)
    channel_io._cleanup_invalid_ios(tree, tree.mp, None, inputs, outputs)


def _names(tree, in_out):
    return [s.name for s in tree.interface.items_tree if s.in_out == in_out]


@pytest.fixture
def tree(monkeypatch):
    monkeypatch.setattr(channel_io, "remove_node", lambda *args, **kwargs: None)
    for name in ("rearrange_mp_frame_nodes", "reconnect_mp_nodes", "rearrange_mp_nodes"):
        monkeypatch.setattr(properties_helper, name, lambda *args, **kwargs: None)
    group = NS(interface=_Interface(), nodes=MagicMock())
    target = NS(**{letter: NS(channel_name="") for letter in "rgba"})
    target.r.channel_name = "Color"
    group.mp = NS(halt_reconnect=False, halt_update=False, layer_preview_mode=False,
                  bake_targets=[target], layers=[], id_data=group)
    group.mp.channels = [
        _channel(group, "Color", enable_alpha=True),
        _channel(group, "Roughness", "VALUE"),
        _channel(group, "Normal", "NORMAL", enable_subdiv_setup=True),
    ]
    _rebuild_sockets(group)
    for socket in group.interface.items_tree:
        socket.linked = True
    return group


@pytest.mark.parametrize("index,new_name", [(0, "Albedo"), (1, "Gloss"), (2, "Bump")])
def test_rename_moves_every_socket_of_the_channel_and_keeps_links(tree, index, new_name):
    channel = tree.mp.channels[index]
    old_name = channel.name
    before = {in_out: _names(tree, in_out) for in_out in ("INPUT", "OUTPUT")}
    sockets = list(tree.interface.items_tree)

    channel.name = new_name
    properties_helper.update_channel_name(channel, NS(window_manager=NS(mptimer=NS(time=""))))

    for in_out, names in before.items():
        assert any(name.startswith(old_name) for name in names)
        assert _names(tree, in_out) == [name.replace(old_name, new_name) for name in names]

    _rebuild_sockets(tree)
    assert set(tree.interface.items_tree) == set(sockets)
    assert all(socket.linked for socket in tree.interface.items_tree)


def test_rename_follows_into_bake_targets(tree):
    channel = tree.mp.channels[0]
    channel.name = "Albedo"
    properties_helper.update_channel_name(channel, NS(window_manager=NS(mptimer=NS(time=""))))
    assert tree.mp.bake_targets[0].r.channel_name == "Albedo"
    assert channel.original_name == "Albedo"
