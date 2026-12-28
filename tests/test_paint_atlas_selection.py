# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Painting follows the last selection, including during baked preview."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
from bpy.types import Object, ShaderNodeMapping

from test_paint_atlas_uv import _execute, _restore, _select_mask, layers, paint, ui_handlers, uv_temp
from mixar.modules.paint.ui.operators import layer_selection_ops


@pytest.mark.parametrize("atlas", [False, True])
def test_back_to_paint_layer_in_baked_preview(paint, atlas):
    paint.mp.use_baked = True
    paint.layer.mapping = paint.layer.segment_name = ""
    paint.nodes["layer"].image = NS(session_uid=20)
    if not atlas:
        paint.layer.masks[0].mapping = paint.layer.masks[0].segment_name = ""
    layers.set_image_paint_canvas(NS(session_uid=21))
    _select_mask(paint.context, 0)
    assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["0"].image
    _select_mask(paint.context)
    assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["layer"].image
    assert paint.uvs.active.name == "Main"


def test_noise_mask_in_baked_preview_has_no_canvas(paint):
    paint.mp.use_baked = True
    paint.layer.masks[1].type = "NOISE"
    paint.layer.masks[1].segment_name = ""
    layers.set_image_paint_canvas(NS(session_uid=21))
    _select_mask(paint.context, 1)
    assert paint.layer.masks[1].active_edit
    assert paint.context.scene.tool_settings.image_paint.canvas is None


def test_select_fill_after_mask(paint, monkeypatch):
    paint.layer.type = "COLOR"
    _select_mask(paint.context, 0)
    monkeypatch.setattr(layer_selection_ops, "bpy", layers.bpy)
    monkeypatch.setattr(layer_selection_ops, "get_active_mpaint_node", ui_handlers.get_active_mpaint_node)
    monkeypatch.setattr(layer_selection_ops, "request_ui_refresh", lambda: None)
    _execute(layer_selection_ops, "LAYERS_OT_SelectLayer", paint.context, index=0)
    assert not paint.layer.masks[0].active_edit
    assert paint.context.scene.tool_settings.image_paint.canvas is None


def test_passive_check_leaves_a_new_canvas_alone(paint):
    _select_mask(paint.context, 1)
    other = NS(session_uid=23)
    layers.set_image_paint_canvas(other)
    ui_handlers._on_mode_change()
    assert paint.context.scene.tool_settings.image_paint.canvas is other
    assert paint.uvs == [paint.uvs.active]


def test_unchanged_fill_mask_mapping_keeps_its_copy(paint):
    paint.layer.type = "COLOR"
    paint.uvs.active.values[0] = .75
    _select_mask(paint.context, 0)
    _select_mask(paint.context, 0)
    temp = paint.uvs.active
    assert temp.values[0] == .375
    paint.nodes["0_map"].vector_type = "VECTOR"
    paint.notify[ShaderNodeMapping, "vector_type"]()
    assert paint.uvs.active is temp


def test_turning_on_baked_preview_after_mask_selection(paint, monkeypatch):
    _select_mask(paint.context, 0)
    baked = NS(session_uid=24)
    mp = paint.mp
    mp.channels, mp.active_channel_index = [NS()], 0
    mp.use_baked, mp.preview_mode, mp.baked_uv_name = True, False, "Main"
    monkeypatch.setattr(layers, "is_bl_newer_than", lambda *args: True)
    monkeypatch.setattr(layers, "set_active_paint_slot_entity", lambda mp: layers.set_image_paint_canvas(baked))
    layers.update_active_mp_channel(mp, paint.context)
    ui_handlers._on_mode_change()
    assert paint.context.scene.tool_settings.image_paint.canvas is baked
    assert paint.uvs == [paint.uvs.active]


@pytest.mark.parametrize("scaled", [False, True])
def test_material_slot_replaces_standalone_fill_mask(paint, scaled):
    paint.layer.type = "COLOR"
    paint.layer.masks[0].segment_name = ""
    if not scaled:
        paint.layer.masks[0].mapping = ""
    paint.uvs.active.values[0] = .75
    _select_mask(paint.context, 0)
    _select_mask(paint.context, 0)
    assert paint.uvs.active.values[0] == (.375 if scaled else .75)
    assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["0"].image
    paint.layer.type, paint.layer.masks = "IMAGE", []
    paint.layer.mapping = paint.layer.segment_name = ""
    paint.nodes["layer"].image = NS(session_uid=22)
    paint.notify[Object, "active_material_index"]()
    assert paint.uvs == [paint.uvs.active]
    assert paint.context.scene.tool_settings.image_paint.canvas is paint.nodes["layer"].image


def test_switch_from_unscaled_mask_to_material_without_paint(paint, monkeypatch):
    paint.layer.masks[0].mapping = paint.layer.masks[0].segment_name = ""
    _select_mask(paint.context, 0)
    monkeypatch.setattr(ui_handlers, "get_active_mpaint_node", lambda: None)
    paint.notify[Object, "active_material_index"]()
    assert paint.context.scene.tool_settings.image_paint.canvas is None


@pytest.mark.parametrize("shift,edited", [(.1875, False), (.1875, True), (.125, True)])
def test_reopen_staging_layer_moved_since_last_selection(paint, shift, edited):
    obj = paint.context.object
    paint.layer.segment_name = ""
    inputs = paint.nodes["layer_map"].inputs
    inputs[1].default_value, inputs[3].default_value = (shift, 0, 0), (1, 1, 1)
    obj.mp.texpaint_translation, obj.mp.texpaint_rotation, obj.mp.texpaint_scale = (.125, 0, 0), (0, 0, 0), (1, 1, 1)
    obj.mp.is_property_set = lambda key: key in vars(obj.mp)
    paint.uvs.active.values[0] = .75
    paint.uvs.active = paint.uvs.new(uv_temp.TEMP_UV)
    paint.uvs.active.values[0] = .875
    if edited:
        paint.mode_set("EDIT")
        paint.uvs.active.values[1] = .125
    layers.set_image_paint_canvas(paint.nodes["layer"].image)
    paint.mode_set("TEXTURE_PAINT")
    _restore(paint, ui_handlers.on_load_post)
    paint.mp.active_layer_index = 0
    assert paint.context.mode == "PAINT_TEXTURE"
    assert paint.uvs.active.values[0] == .75 + shift
    paint.mode_set("OBJECT", notify=True)
    maps = [tuple(uv.values) for uv in paint.uvs]
    assert maps == ([(.75, .5), (.875, .125)] if edited else [(.75, .5)])


def test_edited_paint_copy_survives_a_missed_mode_notification(paint):
    paint.mp.active_layer_index = 0
    paint.mode_set("EDIT")
    paint.uvs.active.values[:] = (.625, .875)
    paint.mode_set("TEXTURE_PAINT")
    _restore(paint, ui_handlers.on_load_post)
    paint.mode_set("OBJECT", notify=True)
    assert [tuple(uv.values) for uv in paint.uvs] == [(.25, .5), (.625, .875)]


def test_single_image_switch_between_ordinary_materials(paint, monkeypatch):
    brick = NS(session_uid=32)
    wall, trim = (NS(name=name, image=brick) for name in ("Wall", "Trim"))
    monkeypatch.setattr(ui_handlers, "get_active_mpaint_node", lambda: None)
    paint.context.object.active_material = wall
    layers.set_image_paint_canvas(brick)
    paint.mode_set("TEXTURE_PAINT", notify=True)
    paint.context.object.active_material = trim
    paint.notify[Object, "active_material_index"]()
    assert paint.context.scene.tool_settings.image_paint.canvas is brick


_CANVAS_ON_ORDINARY_MATERIAL = {
    "atlas": None, "plain": "plain", "paint": "paint", "fill": None,
    "ordinary": "manual", "other": "manual",
}


@pytest.mark.parametrize("end", _CANVAS_ON_ORDINARY_MATERIAL)
@pytest.mark.parametrize("start", _CANVAS_ON_ORDINARY_MATERIAL)
def test_switch_canvas_and_face_pixel(paint, monkeypatch, start, end):
    ctx, layer = paint.context, paint.layer
    paint.uvs.active.values[:] = (.75, .25)
    other = deepcopy(ctx.object)
    other.name, other.session_uid = "B", 2
    ordinary = NS(image=paint.nodes["0"].image)
    layer.mapping = layer.segment_name = ""
    layer.masks[1].mapping = layer.masks[1].segment_name = ""
    paint.nodes["0"].image.name = "atlas"
    paint.nodes["1"].image = NS(name="plain", session_uid=11)
    paint.nodes["layer"].image = NS(name="paint", session_uid=12)
    node = NS(node_tree=paint.mp.id_data)
    monkeypatch.setattr(ui_handlers, "get_active_mpaint_node", lambda: None if ctx.active_object.active_material else node)

    def select(target):
        if target == "other":
            paint.mode_set("OBJECT")
        ctx.active_object = other if target == "other" else ctx.object
        if target in ("ordinary", "other"):
            ctx.active_object.active_material = ordinary
            ctx.active_object.mode = "TEXTURE_PAINT"
            paint.notify[Object, "mode" if target == "other" else "active_material_index"]()
        else:
            ctx.object.active_material = None
            layer.type = "IMAGE" if target == "paint" else "COLOR"
            _select_mask(ctx, {"atlas": 0, "plain": 1}.get(target))
        image = ctx.scene.tool_settings.image_paint.canvas
        pixel = tuple(int(x * 64) for x in ctx.active_object.data.uv_layers.active.values)
        return image and image.name, pixel

    layers.set_image_paint_canvas(NS(name="manual", session_uid=13))
    select(start)
    if start == "atlas":
        assert select(start) == ("atlas", (24, 8))
    expected = _CANVAS_ON_ORDINARY_MATERIAL[start] if end in ("ordinary", "other") else end
    assert select(end) == (None if expected == "fill" else expected, (24, 8) if end == "atlas" else (48, 16))
    if end != "atlas":
        assert paint.uvs == [paint.uvs.active]


def test_reopen_pinned_paint_copy(paint):
    paint.mp.active_layer_index = 0
    paint.uvs.active.pin = [NS(value=True)]
    _restore(paint, ui_handlers.on_load_post)
    paint.mode_set("OBJECT", notify=True)
    assert any(pin.value for uv in paint.uvs[1:] for pin in uv.pin)


def test_repeated_recovery_keeps_each_unwrap(paint):
    for u in (.625, .9375):
        paint.mp.active_layer_index = 0
        paint.uvs.active.values[0] = u
        paint.mode_set("OBJECT", notify=True)
    assert len({uv.name for uv in paint.uvs}) == 3
    assert [uv.values[0] for uv in paint.uvs] == [.25, .625, .9375]


def test_reenter_partial_baked_preview_without_active_channel_image(paint):
    _select_mask(paint.context, 0)
    paint.mp.use_baked = True
    layers.set_image_paint_canvas(None)
    paint.mode_set("OBJECT", notify=True)
    paint.mode_set("TEXTURE_PAINT", notify=True)
    assert paint.context.scene.tool_settings.image_paint.canvas is None
    assert paint.uvs == [paint.uvs.active]
