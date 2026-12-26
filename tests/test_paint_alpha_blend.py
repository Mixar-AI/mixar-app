# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The channel blend setting must not overwrite the alpha compositing math."""

import sys
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

for _name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

from mixar.modules.paint.core.lib.lib import STRAIGHT_OVER  # noqa: E402
from mixar.modules.paint.core.node import check_channel_blend_nodes as blend_nodes  # noqa: E402
from mixar.modules.paint.ui.utils import ui_handlers  # noqa: E402


LIBRARY = ["MULTIPLY", "MULTIPLY", "DIVIDE", "DIVIDE", "MIX"]
BROKEN = ["MULTIPLY", "MIX", "MIX", "MIX", "MIX"]


def _group(modes):
    # Labels and operations in lib.blend's straight-over colour group.
    labels = ["* src1", "t * src2", "", "Divide (Clamped)", "Clamp Switch"]
    nodes = [NS(type="MIX", name=f"Mix.{i:03d}", label=label, blend_type=mode)
             for i, (label, mode) in enumerate(zip(labels, modes))]
    return NS(name=STRAIGHT_OVER + "_Copy.001", library=None, nodes=nodes)


def test_alpha_blend_preserves_library_math_and_applies_clamp(monkeypatch):
    group = _group(LIBRARY)
    blend = NS(type="GROUP", node_tree=group, inputs={"Clamp": NS(default_value=0.)})
    monkeypatch.setattr(blend_nodes, "_create_rgb_blend_node", lambda *args: (blend, False))
    tree = NS(nodes={"Opacity": NS(inputs=[None, NS(default_value=0.)])})
    ch = NS(use_clamp=True, intensity="Opacity", intensity_value=.75)
    blend_nodes._check_rgb_value_blend_nodes(tree, None, NS(type="RGB"), ch, blend, "MIX", True, False, False)
    assert [n.blend_type for n in group.nodes] == LIBRARY
    assert blend.inputs["Clamp"].default_value == 1.
    assert tree.nodes["Opacity"].inputs[1].default_value == .75


@pytest.mark.parametrize("kind", ["damaged", "linked", "custom", "other", "partial", "pristine"])
def test_file_load_only_repairs_the_known_overwritten_group(monkeypatch, kind):
    tree = _group(LIBRARY if kind == "pristine" else BROKEN)
    if kind == "linked":
        tree.library = object()
    if kind == "custom":
        tree.nodes[1].blend_type = "SCREEN"
    if kind == "other":
        tree.name = "Artist's custom group"
    if kind == "partial":
        tree.nodes.pop()
    before = [n.blend_type for n in tree.nodes]
    monkeypatch.setattr(ui_handlers, "bpy", NS(data=NS(node_groups=[tree])))
    for _ in range(2):
        ui_handlers._resume_paint_updates()
        assert [n.blend_type for n in tree.nodes] == (LIBRARY if kind == "damaged" else before)
