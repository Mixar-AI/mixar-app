# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Renaming or removing a material channel preserves surviving sockets and links.

The real name-update callback runs against a fake group interface whose sockets
come from the real channel IO builder. A socket the callback misses keeps the
old name, and the next structural channel change replaces it with an unlinked one.
"""

from copy import deepcopy
import importlib.util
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
        socket.socket_type = socket_type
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
                 "end_backface": "", "ori_max_height_value": 0.1, "id_data": tree, "modifiers": [], **options})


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


class _Channels(list):
    remove = list.pop  # Blender removes by index.

    def move(self, old, new):
        self.insert(new, self.pop(old))


class _Inputs:
    def __init__(self, node):
        self.node = node

    def get(self, name):
        from mixar.modules.paint.core.io.input_outputs.inputs import get_tree_input_by_name
        return get_tree_input_by_name(self.node.node_tree, name)

    def __getitem__(self, index):
        from mixar.modules.paint.core.io.input_outputs.inputs import get_tree_inputs
        return get_tree_inputs(self.node.node_tree)[index]

    def __len__(self):
        return len(_names(self.node.node_tree, "INPUT"))


def _group_node(owner, group, name):
    node = NS(type="GROUP", id_data=owner, node_tree=group, name=name)
    node.inputs = _Inputs(node)
    node.path_from_id = lambda: f'nodes["{name}"]'
    return node


class _LayerChannel:
    modifiers = ()
    enable = True
    enable_transition_ramp = enable_transition_ao = False
    override_type = "OVERRIDE"
    intensity_value = 1.0
    override_value = 0.0
    override_color = (0.0, 0.0, 0.0)
    factor = NS(subtype="FACTOR", default=1.0, soft_min=0.0, soft_max=1.0, description="")
    bl_rna = NS(properties=dict(intensity_value=factor, override_value=factor,
                                override_color=NS(subtype="COLOR", soft_min=0.0, soft_max=1.0, description="")))

    def __init__(self, layer, name):
        self.layer = layer
        self.id_data = layer.id_data
        self.name = name

    def path_from_id(self):
        return f"mp.layers[{self.layer.index}].channels[{self.layer.channels.index(self)}]"


def _operator_module(source, monkeypatch):
    # Load a private copy with a plain base class instead of bpy's mock operator.
    monkeypatch.setattr(sys.modules["bpy.types"], "Operator", object)
    module = importlib.util.module_from_spec(source.__spec__)
    source.__spec__.loader.exec_module(module)
    module.request_ui_refresh = MagicMock()
    return module


@pytest.fixture
def removal(monkeypatch):
    from mixar.modules.paint.core.io.input_outputs import input_outputs_layer_ios as ios
    from mixar.modules.paint.ui.mask import mask_removal
    from mixar.modules.paint.ui.operators import remove_channel

    rebuild = MagicMock(side_effect=lambda layer, tree=None, **kwargs: ios.check_layer_tree_ios(layer, tree))
    monkeypatch.setattr(channel_io, "check_all_layer_channel_io_and_nodes", rebuild)
    monkeypatch.setattr(mask_removal, "remove_mask_channel_nodes", MagicMock())
    for name in ("check_start_end_root_ch_nodes", "check_uv_nodes", "get_active_mpaint_node", "remove_node",
                 "rearrange_layer_nodes", "rearrange_mp_nodes", "reconnect_layer_nodes", "reconnect_mp_nodes"):
        monkeypatch.setattr(channel_io, name, MagicMock())
    monkeypatch.setattr(ios, "create_layer_prop_inputs", lambda *args: (0, False))
    monkeypatch.setattr(ios, "create_mask_prop_inputs", lambda layer, inputs, index, dirty: (index, dirty))
    monkeypatch.setattr(ios, "create_uv_and_texcoord_inputs", lambda *args: (0, False))

    module = _operator_module(remove_channel, monkeypatch)
    # Staging imports both functions directly. Keep the same IO test there.
    module.check_all_layer_channel_io_and_nodes = rebuild
    module.reconnect_mp_nodes = channel_io.reconnect_mp_nodes
    module.remove_node = MagicMock()
    return module


@pytest.fixture
def material(removal):
    from mixar.modules.paint.core.io.input_outputs.input_outputs_layer_ios import check_layer_tree_ios
    from mixar.modules.paint.core.io.input_outputs.inputs import get_tree_input_by_name

    channels = {
        "Color": ("RGB", (0.8, 0.1, 0.2, 1.0)),
        "Metallic": ("VALUE", 0.0),
        "Roughness": ("VALUE", 0.7),
        "Emission": ("RGB", (0.2, 0.3, 0.4, 1.0)),
    }
    names = list(channels)

    def override(group, j, name):
        prop = "override_value" if channels[name][0] == "VALUE" else "override_color"
        return get_tree_input_by_name(group, f".channels[{j}].{prop}")

    tree = NS(interface=_Interface(), nodes={}, animation_data=None, users=1)
    mp = tree.mp = NS(id_data=tree, layers=[], active_channel_index=0, layer_preview_mode=False, preview_mode=False)
    mp.channels = _Channels(_channel(tree, name, kind) for name, (kind, _) in channels.items())
    _rebuild_sockets(tree)
    for i in range(2):
        group = NS(interface=_Interface(), users=1, animation_data=None, mp=NS(is_mpaint_layer_node=True))
        layer = NS(index=i, name=f"Layer {i}", id_data=tree, group_node=str(i), trash_group_node="", parent_idx=-1,
                   type="COLOR", enable=True, masks=[], depth_group_node="")
        tree.nodes[layer.group_node] = _group_node(tree, group, layer.group_node)
        mp.layers.append(layer)
        layer.channels = _Channels(_LayerChannel(layer, name) for name in names)
        for _ in range(2):
            layer.masks.append(NS(type="IMAGE", channels=_Channels(names)))
        check_layer_tree_ios(layer)
        for j, name in enumerate(names):
            override(group, j, name).default_value = channels[name][1]
            get_tree_input_by_name(group, f".channels[{j}].intensity_value").default_value = (i + j + 1) / 10

    node = _group_node(NS(animation_data=None), tree, "Paint")
    removal.get_active_mpaint_node = lambda: node
    return tree, channels, override


def _remove(removal, tree, index):
    tree.mp.active_channel_index = index
    operator = removal.CHANNELS_OT_RemoveChannel()
    operator.channel_index = -1
    operator.report = MagicMock()
    assert "UNDO" in operator.bl_options
    assert operator.execute(None) == {"FINISHED"}, operator.report.call_args


@pytest.mark.parametrize("owner", ["layer", "mask"])
@pytest.mark.parametrize("change", ["missing", "extra"])
def test_remove_refuses_mismatched_channel_counts(removal, material, owner, change):
    tree, _, _ = material
    mp = tree.mp
    layer = mp.layers[-1]
    channels = layer.channels if owner == "layer" else layer.masks[-1].channels
    if change == "extra":
        channels.append(_LayerChannel(layer, "Extra") if owner == "layer" else "Extra")
    else:
        channels.pop()
    tree.animation_data = NS(action=None, drivers=[NS(data_path="mp.channels[0].ori_alpha_value")])

    def state():
        groups = [tree] + [node.node_tree for node in tree.nodes.values()]
        return (mp.active_channel_index, list(mp.channels), [list(layer.channels) for layer in mp.layers],
                [list(mask.channels) for layer in mp.layers for mask in layer.masks],
                [[(s, s.name, getattr(s, "default_value", None)) for s in g.interface.items_tree] for g in groups],
                [driver.data_path for driver in tree.animation_data.drivers])

    before = state()
    operator = removal.CHANNELS_OT_RemoveChannel()
    operator.channel_index = 0
    operator.report = MagicMock()
    assert operator.execute(None) == {"CANCELLED"}
    assert state() == before
    level, message = operator.report.call_args.args
    assert level == {"ERROR"} and layer.name in message and "channel" in message.lower()
    assert f"{len(channels)} ≠ {len(mp.channels)}" in message


@pytest.mark.parametrize("index", [0, 1, 3])
def test_remove_preserves_layer_values_and_mask_channels(removal, material, index):
    from mixar.modules.paint.core.io.input_outputs.inputs import get_tree_input_by_name

    tree, channels, override = material
    mp = tree.mp
    names = list(channels)
    outputs = [s for s in tree.interface.items_tree if s.in_out == "OUTPUT"]
    _remove(removal, tree, index)
    kept = names[:index] + names[index + 1:]
    assert [s for s in tree.interface.items_tree if s.in_out == "OUTPUT"] == outputs[:index] + outputs[index + 1:]
    assert mp.active_channel_index == min(index, len(kept) - 1)
    for layer in mp.layers:
        group = tree.nodes[layer.group_node].node_tree
        assert _names(group, "OUTPUT") == kept
        assert [ch.name for ch in layer.channels] == kept
        for j, name in enumerate(kept):
            assert override(group, j, name).default_value == channels[name][1]
            socket = get_tree_input_by_name(group, f".channels[{j}].intensity_value")
            assert socket.default_value == (layer.index + names.index(name) + 1) / 10
        assert all(mask.channels == kept for mask in layer.masks)
        channel_io.reconnect_layer_nodes.assert_any_call(layer)
    channel_io.reconnect_mp_nodes.assert_called_once_with(tree)


@pytest.mark.parametrize("index,keyed", [(0, "Metallic"), (1, "Roughness"), (3, "Roughness")])
def test_remove_keeps_animation_on_its_channel(removal, material, monkeypatch, index, keyed):
    tree, channels, _ = material
    names = list(channels)
    curves, drivers = [], []
    monkeypatch.setitem(sys.modules, "bpy_extras.anim_utils", NS(
        animdata_get_channelbag_for_assigned_slot=lambda ad: ad.action.bag))
    tree.animation_data = NS(action=NS(users=1, bag=NS(fcurves=curves)), action_slot=1, drivers=drivers)

    def socket_path(layer, j, prop):
        node = tree.nodes[layer.group_node]
        slot = _names(node.node_tree, "INPUT").index(f".channels[{j}].{prop}")
        return f'nodes["{node.name}"].inputs[{slot}].default_value'

    def properties(j):
        return [f"mp.channels[{j}].ori_alpha_value",
                f"mp.layers[0].channels[{j}].modifiers[0].math_r_val",
                f"mp.layers[1].masks[1].channels[{j}].enable"]

    for j, name in enumerate(names):
        for path in properties(j):
            curves.append(NS(data_path=path, owner=name))
    keyed_index = names.index(keyed)
    for layer, collection in zip(tree.mp.layers, (curves, drivers)):
        collection.append(NS(data_path=socket_path(layer, index, "intensity_value"), owner=names[index]))
        collection.append(NS(data_path=socket_path(layer, keyed_index, "override_value"), owner=keyed))

    _remove(removal, tree, index)
    new_index = [ch.name for ch in tree.mp.channels].index(keyed)
    for layer, collection in zip(tree.mp.layers, (curves, drivers)):
        inputs = [fc for fc in collection if fc.data_path.startswith("nodes[")]
        assert [(fc.owner, fc.data_path) for fc in inputs] == [(keyed, socket_path(layer, new_index, "override_value"))]
    assert all(fc.owner != names[index] for fc in curves + drivers)
    assert {fc.data_path: fc.owner for fc in curves if fc.data_path.startswith("mp.")} == {
        path: ch.name for j, ch in enumerate(tree.mp.channels) for path in properties(j)
    }


@pytest.mark.parametrize("name,case", [
    ("Roughness", "layer"), (".Roughness", "layer"), ("Roughness", "outer"), (".Roughness", "disable")])
def test_named_input_stays_on_the_socket(removal, material, name, case):
    from mixar.modules.paint.core.io.input_outputs.input_outputs_layer_ios import check_layer_tree_ios

    tree, _, _ = material
    layer = tree.mp.layers[1]
    node = removal.get_active_mpaint_node() if case == "outer" else tree.nodes[layer.group_node]
    socket = node.inputs.get("Roughness")
    socket.name = tree.mp.channels[2].name = name

    def path_from_id(prop):
        slot = _names(node.node_tree, "INPUT").index(name)
        return f'{node.path_from_id()}.inputs[{slot}].{prop}'

    socket.path_from_id = path_from_id
    driver = NS(data_path=path_from_id("default_value"))
    node.id_data.animation_data = NS(action=None, action_slot=None, drivers=[driver])
    layer.channels[1].enable = case != "disable"
    check_layer_tree_ios(layer)
    assert driver.data_path == path_from_id("default_value")
    _remove(removal, tree, 1)
    assert driver.data_path == path_from_id("default_value")


@pytest.fixture
def move(removal, material, monkeypatch):
    from mixar.modules.paint.ui.operators import move_channel

    module = _operator_module(move_channel, monkeypatch)
    module.get_active_mpaint_node = removal.get_active_mpaint_node
    move = module.CHANNELS_OT_MoveChannel()
    move.channel_index, move.direction, move.report = 2, "UP", MagicMock()
    return move


def test_move_then_remove_keeps_values_masks_and_animation(removal, material, move):
    tree, _, override = material
    group = tree.nodes["0"].node_tree
    group.users, group.copy = 2, lambda: deepcopy(group)
    tree.mp.layers[0].depth_group_node = "Depth"
    depth = NS(nodes={"Depth": NS(node_tree=group)})
    tree.nodes["Parallax"] = NS(node_tree=NS(nodes={"_depth_source_0": NS(node_tree=depth)}))
    driver = NS(data_path="mp.layers[0].masks[1].channels[2].enable")
    path = f'nodes["0"].inputs[{_names(group, "INPUT").index(".channels[2].override_value")}].default_value'
    tree.animation_data = NS(action=None, action_slot=None, drivers=[driver, NS(data_path=path)])
    assert move.execute(None) == {"FINISHED"}, move.report.call_args
    assert tree.animation_data.drivers[1].data_path == path
    channel_io.check_all_layer_channel_io_and_nodes.assert_not_called()
    assert removal.get_active_mpaint_node().inputs[2].name == "Roughness"
    assert tree.nodes["0"].node_tree is depth.nodes["Depth"].node_tree
    channel_io.reconnect_layer_nodes.assert_not_called()
    _remove(removal, tree, 3)
    for layer in tree.mp.layers:
        group = tree.nodes[layer.group_node].node_tree
        assert override(group, 1, "Roughness").default_value == 0.7
        assert override(group, 2, "Metallic").default_value == 0.0
        assert all(mask.channels == ["Color", "Roughness", "Metallic"] for mask in layer.masks)
    assert driver.data_path == "mp.layers[0].masks[1].channels[1].enable"


@pytest.mark.parametrize("shared_root", [False, True])
def test_shared_layer_keeps_the_original_interface(removal, material, shared_root):
    tree, _, _ = material
    original = tree.nodes["0"].node_tree
    original.users = 2
    original.copy = lambda: deepcopy(original)
    if shared_root:
        tree.users = 2
        tree.copy = lambda: deepcopy(tree)
    before = [(s, s.name) for s in original.interface.items_tree]
    _remove(removal, tree, 1)
    edited = removal.get_active_mpaint_node().node_tree
    if shared_root:
        assert len(tree.mp.channels) == 4
    assert [(s, s.name) for s in original.interface.items_tree] == before
    assert _names(edited.nodes["0"].node_tree, "OUTPUT") == ["Color", "Roughness", "Emission"]


def test_shared_action_keeps_original_slot_keys(removal, material, monkeypatch):
    class AnimData(NS):
        def __setattr__(self, name, value):
            if name == "action":
                self.action_slot_handle = 0
            super().__setattr__(name, value)

    tree, _, _ = material
    monkeypatch.setitem(sys.modules, "bpy_extras.anim_utils", NS(
        animdata_get_channelbag_for_assigned_slot=lambda ad: ad.action.bags.get(ad.action_slot_handle)))
    paths = ["mp.channels[1].ori_alpha_value", "mp.channels[2].ori_alpha_value"]
    action = NS(users=2, bags={4: NS(fcurves=[NS(data_path=p) for p in paths])})
    ad = tree.animation_data = AnimData(action=action, action_slot_handle=4, action_slot=4, drivers=[])
    action.copy = lambda: deepcopy(action)
    _remove(removal, tree, 1)
    assert ad.action_slot_handle == 4
    assert [fc.data_path for fc in action.bags[4].fcurves] == paths
    assert [fc.data_path for fc in ad.action.bags[4].fcurves] == paths[:1]


@pytest.mark.parametrize("index", [1, 3])
def test_linked_socket_survives_in_place(removal, material, index):
    tree, _, override = material
    group = tree.nodes["0"].node_tree
    socket = override(group, 2, "Roughness")
    socket.linked = True
    _remove(removal, tree, index)
    assert override(group, 1 if index == 1 else 2, "Roughness") is socket
    assert socket.linked


@pytest.mark.parametrize("moving", [False, True])
@pytest.mark.parametrize("missing", ["group", "tree", "foreign"])
def test_invalid_second_layer_cancels_before_editing_first(removal, material, move, moving, missing):
    tree, _, _ = material
    if missing == "group":
        del tree.nodes["1"]
    elif missing == "tree":
        tree.nodes["1"].node_tree = None
    else:
        tree.nodes["1"].node_tree.mp.is_mpaint_layer_node = False
    tree.users, tree.copy = 2, MagicMock(side_effect=lambda: deepcopy(tree))
    operator = move if moving else removal.CHANNELS_OT_RemoveChannel()
    operator.channel_index, operator.report = 1, MagicMock()
    assert operator.execute(None) == {"CANCELLED"}
    assert "Layer 'Layer 1' not found" in operator.report.call_args.args[1]
    tree.copy.assert_not_called()
    removal.remove_node.assert_not_called()


@pytest.mark.parametrize("sole", [False, True])
def test_remove_exits_channel_preview(removal, material, sole):
    tree, _, _ = material
    if sole:
        for index in (3, 2, 1):
            _remove(removal, tree, index)
    tree.mp.preview_mode = True
    _remove(removal, tree, 0 if sole else 1)
    assert not tree.mp.preview_mode


def test_remove_cleans_opacity_and_clamp(removal, material):
    tree, _, _ = material
    root, layer = tree.mp.channels[0], tree.mp.layers[0].channels[0]
    _remove(removal, tree, 0)
    removal.remove_node.assert_any_call(tree, root, "clamp")
    removal.remove_node.assert_any_call(tree.nodes["0"].node_tree, layer, "layer_intensity")
