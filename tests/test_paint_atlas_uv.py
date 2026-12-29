# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Texture painting uses the selected element's UVs even on a shared image."""

import ast
from copy import deepcopy
from functools import partial
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from bpy.types import NodeSocketVectorTranslation, Object

for _name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

from mixar.modules.paint.core.element.uv_helpers import uv_mirror, uv_temp, uv_transform
from mixar.modules.paint.ui.operators import mask_operators, operators_helper_layer as layers
from mixar.modules.paint.ui.utils import ui_handlers
from mixar.modules.paint.utils import blender_commons


class Mesh(dict):
    is_editmode = False


class UVs(list):
    def get(self, name):
        return next((uv for uv in self if uv.name == name), None)

    def __contains__(self, name):
        return self.get(name) is not None

    def new(self, name):
        values = self.active.values.copy()
        data = NS(foreach_get=lambda key, dest: np.copyto(dest, values),
                  foreach_set=lambda key, src: np.copyto(values, src))
        uv = NS(name=name, values=values, data=data, pin=[])
        self.append(uv)
        return uv


def _point_matrix(rows):
    # mathutils is unavailable outside Blender. These maps have zero rotation.
    matrix = np.eye(4)
    matrix[:3, :3] = rows
    return NS(rotate=lambda rotation: None, to_4x4=lambda: matrix)


def _select_mask(context, index=None):
    operator = "LAYERS_OT_DeselectMask" if index is None else "LAYERS_OT_SelectMask"
    _execute(mask_operators, operator, context, layer_index=0, mask_index=index)


def _execute(module, operator, context, **kwargs):
    # bpy.types.Operator is mocked, so execute its actual method in the module.
    path = Path(module.__file__)
    cls = next(n for n in ast.parse(path.read_text()).body
               if isinstance(n, ast.ClassDef) and n.name == operator)
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "execute")
    ns = vars(module).copy()
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), ns)
    assert ns["execute"](NS(**kwargs), context) == {"FINISHED"}


@pytest.fixture
def paint(monkeypatch):
    original = NS(name="Main", values=np.array([.25, .5], dtype=np.float32))
    original.data = NS(foreach_get=lambda key, dest: np.copyto(dest, original.values))
    uvs = UVs([original])
    uvs.active = original
    mesh = Mesh()
    mesh.uv_layers, mesh.color_attributes, mesh.loops = uvs, {}, [0]
    obj = MagicMock(mode="OBJECT", type="MESH", mp=NS(), modifiers=[], data=mesh, active_material=None)
    obj.name, obj.session_uid = "A", 1
    scene = NS(tool_settings=NS(image_paint=NS(mode="MATERIAL")))
    context = NS(object=obj, active_object=obj, mode="OBJECT", scene=scene,
                 window_manager=NS(mpui=NS(), mixar_ui=NS()))

    class PaintTree(NS):
        # Selecting a mask sets the parent index, even if it hasn't changed.
        active_layer_index = property(lambda self: 0, lambda self, i: layers.update_layer_index(self, context))

    mp = PaintTree(layer_preview_mode=False, use_baked=False)
    nodes = {}
    mp.id_data = NS(mp=mp, nodes={"layer": NS(type="GROUP", inputs={}, node_tree=NS(nodes=nodes))})
    atlas = NS(session_uid=10)

    def element(key, path, offset):
        nodes[key] = NS(image=atlas)
        nodes[key + "_map"] = NS(vector_type="POINT", inputs=[
            None, NS(default_value=(offset, 0, 0)), NS(default_value=(0, 0, 0)),
            NS(default_value=(.5, .5, 1))])
        return NS(type="IMAGE", active_edit=False, use_baked=False, source=key, baked_source="",
                  mapping=key + "_map", uv_name="Main", group_node="", id_data=mp.id_data,
                  segment_name=key, texcoord_type="UV", path_from_id=lambda: path)

    layer = element("layer", "mp.layers[0]", .25)
    layer.group_node, layer.trash_group_node, layer.source_group = "layer", "", ""
    layer.channels = []
    layer.masks = [element(str(i), f"mp.layers[0].masks[{i}]", i * .5) for i in range(2)]
    mp.layers = [layer]

    def mode_set(mode, *, notify=False):
        obj.mode = mode
        context.mode = "PAINT_TEXTURE" if mode == "TEXTURE_PAINT" else mode
        if notify and callbacks:
            callbacks[Object, "mode"]()

    fake = MagicMock(context=context)
    fake.ops.object.mode_set.side_effect = mode_set
    fake.data.images = []
    fake.data.objects = {"A": obj}
    monkeypatch.setattr(uv_temp, "bpy", fake, raising=False)
    monkeypatch.setattr(uv_temp, "_paint_owner", None, raising=False)
    monkeypatch.setattr(ui_handlers, "mark_ui_needs_update", MagicMock())
    monkeypatch.setattr(ui_handlers, "_restore_preferences", MagicMock())
    for module in (layers, mask_operators, ui_handlers):
        monkeypatch.setattr(module, "bpy", fake)
        monkeypatch.setattr(module, "get_active_mpaint_node", lambda: NS(node_tree=mp.id_data), raising=False)
    monkeypatch.setattr(layers, "get_active_object", lambda: obj)
    monkeypatch.setattr(layers, "get_active_material", lambda: None)
    monkeypatch.setattr(layers, "get_all_objects_with_same_materials", lambda *a, **kw: [obj])
    monkeypatch.setattr(layers, "set_active_paint_slot_entity", MagicMock())

    def set_canvas(image):
        scene.tool_settings.image_paint.mode, scene.tool_settings.image_paint.canvas = "IMAGE", image

    for module in (layers, uv_temp, blender_commons):
        monkeypatch.setattr(module, "set_image_paint_canvas", set_canvas, raising=False)
    monkeypatch.setattr(mask_operators, "request_ui_refresh", MagicMock())
    monkeypatch.setattr(uv_mirror, "Vector", lambda xyz: np.array((*xyz, 1)))
    monkeypatch.setattr(uv_transform, "Matrix", _point_matrix)
    monkeypatch.setattr(ui_handlers, "msgbus", fake.msgbus, raising=False)
    ui_handlers.register()
    callbacks = {c.kwargs["key"]: partial(c.kwargs["notify"], *c.kwargs["args"])
                 for c in fake.msgbus.subscribe_rna.call_args_list}
    return NS(context=context, mp=mp, layer=layer, uvs=uvs, mode_set=mode_set, nodes=nodes, notify=callbacks)


@pytest.mark.parametrize("object_linked", [False, True])
def test_layer_switch_enters_paint_before_mapping(paint, monkeypatch, object_linked):
    if object_linked:
        paint.mode_set("TEXTURE_PAINT")
        monkeypatch.setattr(layers, "get_all_objects_with_same_materials", lambda *a, **kw: [])
    paint.layer.segment_name = ""
    paint.mp.active_layer_index = 0
    assert paint.context.mode == "PAINT_TEXTURE"
    assert tuple(paint.uvs.active.values) == (.375, .25)


def test_plain_layer_keeps_mirror_offsets(paint):
    mirror = _add_mirror(paint.context.object)
    paint.layer.mapping = paint.layer.segment_name = ""
    layers.update_layer_index(paint.mp, paint.context)
    assert (mirror.offset_u, mirror.offset_v) == (.3, .4)
    assert paint.uvs == [paint.uvs.active]


def test_reset_plain_layer_offset(paint):
    paint.layer.segment_name = ""
    inputs = paint.nodes["layer_map"].inputs
    inputs[1].default_value, inputs[3].default_value = (0, 0, 0), (1, 1, 1)
    paint.mp.active_layer_index = 0
    for x in (.125, 0):
        inputs[1].default_value = (x, 0, 0)
        if paint.notify:
            paint.notify[NodeSocketVectorTranslation, "default_value"]()
        assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["layer"].image
    assert paint.context.mode == "PAINT_TEXTURE" and paint.uvs.active.name == "Main"


@pytest.mark.parametrize("uniform", [False, True])
def test_mask_buttons_retarget_the_same_image_while_painting(paint, uniform):
    mask = paint.layer.masks[0]
    mask.enable_uniform_scale, mask.uniform_scale_value = uniform, 1
    _select_mask(paint.context, 1)
    assert tuple(paint.uvs.active.values) == (.625, .25)
    assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["1"].image
    _select_mask(paint.context, 0)
    assert tuple(paint.uvs.active.values) == (.125, .25)
    assert len(paint.uvs) == 2
    assert tuple(paint.uvs[0].values) == (.25, .5)


@pytest.mark.parametrize("preview", [False, True], ids=["atlas", "baked_preview"])
def test_switch_to_plain_mask(paint, preview):
    if preview:
        paint.mp.use_baked, paint.layer.type = True, "COLOR"
        layers.set_image_paint_canvas(object())
    else:
        _select_mask(paint.context, 0)
        assert tuple(paint.uvs.active.values) == (.125, .25)
    paint.layer.masks[1].mapping = paint.layer.masks[1].segment_name = ""
    paint.nodes["1"].image = NS(session_uid=11)
    _select_mask(paint.context, 1)
    assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["1"].image
    assert paint.uvs == [paint.uvs.active]
    assert tuple(paint.uvs.active.values) == (.25, .5)


@pytest.mark.parametrize("vector", ["UV", "Layer"], ids=["own_uv", "mask_uses_layer_vector"])
def test_mask_vector(paint, vector):
    paint.uvs.active.values[0] = .75
    paint.layer.segment_name = ""
    paint.nodes["layer_map"].inputs[1].default_value = (0, 0, 0)
    mask = paint.layer.masks[0]
    mask.texcoord_type, mask.segment_name = vector, ""
    paint.nodes["0_map"].inputs[3].default_value = (1, 1, 1)
    mask.uv_name = paint.uvs.new("Rotated").name
    paint.mp.active_layer_index = 0
    _select_mask(paint.context, 0)
    assert paint.uvs.active.name == ("Rotated" if vector == "UV" else uv_temp.TEMP_UV)
    assert paint.uvs.active.values[0] == (.75 if vector == "UV" else .375)


@pytest.mark.parametrize("scaled", [True, False])
def test_enter_paint_later_then_leave(paint, scaled):
    paint.layer.type = "COLOR"
    paint.layer.masks[1].active_edit = True
    if not scaled:
        paint.layer.masks[1].segment_name = ""
        inputs = paint.nodes["1_map"].inputs
        inputs[1].default_value, inputs[3].default_value = (0, 0, 0), (1, 1, 1)
    layers.update_layer_index(paint.mp, paint.context)
    assert len(paint.uvs) == 1
    paint.mode_set("TEXTURE_PAINT", notify=True)
    assert tuple(paint.uvs.active.values) == ((.625, .25) if scaled else (.25, .5))
    assert len(paint.uvs) == (2 if scaled else 1)
    if scaled:
        assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["1"].image
    else:
        assert paint.context.scene.tool_settings.image_paint.mode == "MATERIAL"
    paint.mode_set("OBJECT", notify=True)
    assert len(paint.uvs) == 1
    assert paint.uvs.active is paint.uvs[0]


def _add_mirror(obj):
    if not obj.modifiers:
        obj.mp.ori_offset_u = obj.mp.ori_offset_v = 0
    mirror = NS(type="MIRROR", persistent_uid=1, offset_u=.3, offset_v=.4, use_mirror_u=False, use_mirror_v=False,
                mirror_offset_u=0, mirror_offset_v=0)
    obj.modifiers.append(mirror)
    return mirror


def _restore(paint, handler):
    pending = []
    timers = ui_handlers.bpy.app.timers
    timers.is_registered.side_effect = pending.__contains__
    timers.register.side_effect = lambda callback, **kwargs: pending.append(callback)
    before = paint.uvs.active
    handler(None)
    assert paint.uvs.active is before
    while pending:
        pending.pop()()


@pytest.mark.parametrize("handler", [ui_handlers.on_undo_post, ui_handlers.on_redo_post,
                                     ui_handlers.on_load_post])
def test_restore_without_mode_notification(paint, handler):
    paint.layer.masks[1].active_edit = True
    mirror = _add_mirror(paint.context.object)
    paint.mode_set("TEXTURE_PAINT")
    _restore(paint, handler)
    assert tuple(paint.uvs.active.values) == (.625, .25)
    assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["1"].image
    assert (mirror.offset_u, mirror.offset_v) == (.15, .2)

    paint.mode_set("OBJECT")
    _restore(paint, handler)
    assert paint.uvs == [paint.uvs.active]
    assert (mirror.offset_u, mirror.offset_v) == (.3, .4)


def test_edit_mode_unwrap_survives_return_to_paint(paint):
    mirror = _add_mirror(paint.context.object)
    _select_mask(paint.context, 1)
    paint.mode_set("EDIT", notify=True)
    edit_offsets = mirror.offset_u, mirror.offset_v
    paint.uvs.active.values[:] = (.75, 1)
    paint.mode_set("TEXTURE_PAINT", notify=True)
    assert tuple(paint.uvs[0].values) == (.75, 1)
    assert tuple(paint.uvs.active.values) == (.875, .5)
    assert edit_offsets == (.3, .4)


def test_selected_linked_duplicate_keeps_its_offsets_and_shared_paint_uv(paint, monkeypatch):
    obj = paint.context.object
    other = NS(type="MESH", mode="OBJECT", data=obj.data, modifiers=[], mp=NS())
    mirror = _add_mirror(other)
    monkeypatch.setattr(layers, "get_all_objects_with_same_materials", lambda *a, **kw: [obj, other])
    layers.update_layer_index(paint.mp, paint.context)
    assert tuple(paint.uvs.active.values) == (.375, .25)
    assert (mirror.offset_u, mirror.offset_v) == (.3, .4)


def test_material_switch_before_edit_restores_the_named_source(paint, monkeypatch):
    other = paint.uvs.new("Other")
    paint.layer.masks[0].uv_name = other.name
    _select_mask(paint.context, 0)
    monkeypatch.setattr(ui_handlers, "get_active_mpaint_node", lambda: None)
    paint.mode_set("EDIT", notify=True)
    paint.uvs.active.values[:] = (.75, 1)
    layers.update_layer_index(paint.mp, paint.context)
    assert tuple(other.values) == (.75, 1)


@pytest.mark.parametrize("mixar", [False, True])
def test_material_index_switch_unbinds_the_atlas(paint, monkeypatch, mixar):
    mirror = _add_mirror(paint.context.object)
    _select_mask(paint.context, 0)
    assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["0"].image
    if mixar:
        paint.layer.masks = []
        paint.layer.mapping = paint.layer.segment_name = ""
        paint.nodes["layer"].image = NS(session_uid=11)
    else:
        monkeypatch.setattr(ui_handlers, "get_active_mpaint_node", lambda: None)
    paint.notify[Object, "active_material_index"]()
    assert paint.uvs == [paint.uvs.active] and mirror.offset_u == .3
    assert paint.context.scene.tool_settings.image_paint.canvas is (paint.nodes["layer"].image if mixar else None)


@pytest.mark.parametrize("edited", [False, True], ids=["reselect", "edited_mirror"])
def test_open_release_temp_uv(paint, edited):
    obj = paint.context.object
    mirror = _add_mirror(obj)
    paint.layer.type, paint.layer.masks[0].active_edit = "COLOR", True
    obj.mp.ori_offset_u, mirror.offset_u = (.0, .7) if edited else (.3, .15)
    obj.mp.texpaint_translation, obj.mp.texpaint_rotation, obj.mp.texpaint_scale = (0, 0, 0), (0, 0, 0), (.5, .5, 1)
    paint.uvs.active = paint.uvs.new(uv_temp.TEMP_UV)
    paint.uvs.active.values[:] = (.125, .25)
    paint.mode_set("TEXTURE_PAINT")
    _restore(paint, ui_handlers.on_load_post)
    if not edited:
        _select_mask(paint.context, 0)
    assert paint.context.mode == "PAINT_TEXTURE" and mirror.offset_u == (.7 if edited else .15)
    assert tuple(paint.uvs.active.values) == (.125, .25)
    paint.mode_set("OBJECT", notify=True)
    assert mirror.offset_u == (.7 if edited else .3)
    if not edited:
        assert paint.uvs == [paint.uvs.active]


def test_unowned_uv_with_reserved_name_survives(paint):
    other = paint.uvs.new(uv_temp.TEMP_UV)
    _select_mask(paint.context, 0)
    assert paint.uvs.get(uv_temp.TEMP_UV) is other
    assert paint.context.mode == "OBJECT"


def test_scene_switch_restores_before_undo_step(paint):
    from mixar.modules.space_mixie_chat.ui.operators import scene_tab_ops as tabs
    context = paint.context
    obj = context.object
    mirror = _add_mirror(obj)
    _select_mask(context, 0)
    context.scene.objects = [obj]
    context.scene.view_layers = [NS(objects=NS(active=obj))]
    context.window_manager.mixar_per_tab_undo = True
    context.window_manager.windows = [NS(scene=context.scene)]
    context.temp_override = MagicMock()
    snapshots = []

    def snapshot(*args, **kwargs):
        snapshots.append((obj.mode, paint.uvs.active.name, len(paint.uvs), mirror.offset_u))

    with patch.multiple(tabs, bpy=layers.bpy, _running=lambda scene: False, is_lane_scene=lambda scene: False,
                        push_undo_step=snapshot, slog=MagicMock()):
        assert tabs.leave_modes_for_switch(context.scene)
    assert snapshots == [("OBJECT", "Main", 1, .3)]


@pytest.mark.parametrize("shared", [False, True])
def test_alt_q_transfers_mirror(paint, monkeypatch, shared):
    a = paint.context.object
    b = deepcopy(a)
    b.name, b.session_uid, b.mode = "B", 2, "TEXTURE_PAINT"
    if shared:
        b.data = a.data
    layers.bpy.data.objects["B"] = b
    first, second = _add_mirror(a), _add_mirror(b)
    _select_mask(paint.context, 1)
    a.mode = "OBJECT"
    paint.context.active_object = b
    if not shared:
        monkeypatch.setattr(ui_handlers, "get_active_mpaint_node", lambda: None)
    ui_handlers._on_mode_change()
    assert (first.offset_u, second.offset_u) == (.3, .15 if shared else .3)
    if not shared:
        assert paint.uvs == [paint.uvs.active]
        assert paint.context.scene.tool_settings.image_paint.canvas is None
    b.mode = "OBJECT"
    ui_handlers._on_mode_change()
    assert (first.offset_u, second.offset_u) == (.3, .3)


def test_send_selection_restores_only_copy(paint, monkeypatch):
    from mixar.modules.space_mixie_chat.core import scene_tab_send as tabs
    obj = paint.context.object
    mirror = _add_mirror(obj)
    _select_mask(paint.context, 0)
    obj.copy, obj.data.copy = lambda: deepcopy(obj), lambda: deepcopy(obj.data)
    linked = []
    target = NS(name="B", collection=NS(objects=NS(link=linked.append)))
    monkeypatch.setattr(tabs, "is_lane_scene", lambda scene: False)
    monkeypatch.setattr(tabs, "slog", MagicMock())
    tabs.send_selection_to_scene(paint.context.scene, target, [obj])
    uvs = linked[0].data.uv_layers
    assert uvs == [uvs.active] and linked[0].modifiers[0].offset_u == .3
    assert len(paint.uvs) == 2 and mirror.offset_u == .15
    assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["0"].image


@pytest.mark.parametrize("rename", [False, True])
def test_rename_and_edit_one_mirror_axis(paint, rename):
    obj = paint.context.object
    mirror = _add_mirror(obj)
    _select_mask(paint.context, 0)
    mirror.offset_u = .7
    if rename:
        obj.name, layers.bpy.data.objects = "Renamed", {"Renamed": obj}
    paint.mode_set("OBJECT", notify=True)
    assert (mirror.offset_u, mirror.offset_v) == (.7, .4)


def test_mirror_reordered_while_painting(paint):
    obj = paint.context.object
    original = _add_mirror(obj)
    _select_mask(paint.context, 0)
    new = _add_mirror(obj)
    new.offset_u, new.persistent_uid = .8, 2
    obj.modifiers.reverse()
    paint.mode_set("OBJECT", notify=True)
    assert (original.offset_u, new.offset_u) == (.3, .8)


@pytest.mark.parametrize("case", ["full_mask", "full_layer", "failed_copy"])
def test_uv_failure_leaves_source_and_no_canvas(paint, monkeypatch, case):
    mirror = _add_mirror(paint.context.object)
    slots = 1 if case == "failed_copy" else 8
    for i in range(1, slots):
        paint.uvs.new(str(i))
    if case == "failed_copy":
        monkeypatch.setattr(uv_temp, "apply_uv_transformation", MagicMock(side_effect=RuntimeError))
    else:
        paint.uvs.new = lambda name: None
    if case == "full_layer":
        paint.mp.active_layer_index = 0
    else:
        _select_mask(paint.context, 1)
    assert paint.context.scene.tool_settings.image_paint.canvas is None
    assert paint.context.mode == "OBJECT"
    assert len(paint.uvs) == slots and paint.uvs.active.name == "Main"
    assert (mirror.offset_u, mirror.offset_v) == (.3, .4)


def test_back_to_fill_clears_the_atlas(paint):
    paint.layer.type = "COLOR"
    _select_mask(paint.context, 1)
    _select_mask(paint.context)
    assert paint.context.mode == "OBJECT"
    assert paint.context.scene.tool_settings.image_paint.canvas is None
    assert paint.uvs == [paint.uvs.active]


@pytest.mark.parametrize("mask", [True, False])
def test_edit_mapping_then_undo_redo_in_paint(paint, mask):
    if mask:
        _select_mask(paint.context, 0)
    else:
        layers.update_layer_index(paint.mp, paint.context)
    mapping = paint.nodes["0_map" if mask else "layer_map"]
    start = mapping.inputs[1].default_value
    moved = (.5, 0, 0)
    mapping.inputs[1].default_value = moved
    paint.notify[NodeSocketVectorTranslation, "default_value"]()
    assert paint.uvs.active.values[0] == .625
    for handler, offset in ((ui_handlers.on_undo_post, start), (ui_handlers.on_redo_post, moved)):
        mapping.inputs[1].default_value = offset
        _restore(paint, handler)
        assert paint.uvs.active.values[0] == offset[0] + .125


def test_same_mapping_new_source_after_undo(paint):
    rotated = paint.uvs.new("Rotated")
    rotated.values[:] = (.75, .5)
    _select_mask(paint.context, 0)
    temp = paint.uvs.active
    ui_handlers._on_mode_change()
    assert paint.uvs.active is temp
    paint.layer.masks[0].uv_name = rotated.name
    ui_handlers._on_mode_change()
    assert tuple(paint.uvs.active.values) == (.375, .25)
