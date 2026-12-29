# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Placement hands the next key to the native inline editor in both hosts."""

import ast
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / 'src/scripts/mixar/modules/moodboard'
NATIVE = ROOT / 'src/source/blender/editors/space_mixie'


@pytest.fixture
def placement():
    constants = ast.parse((MODULE / 'constants.py').read_text(encoding='utf-8'))
    navigation = next(n for n in constants.body if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == 'TEXTBOX_NAVIGATION_EVENTS'
                              for t in n.targets))
    tree = ast.parse((MODULE / 'ui/operators/textbox_add_ops.py').read_text(encoding='utf-8'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
               and n.name == 'MIXIE_OT_moodboard_add_textbox')
    fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'modal')
    scope = {'bpy': Mock(), 'end_preview': Mock(), '_tag_moodboard_redraw': Mock()}
    exec(compile(ast.Module(body=[navigation, fn], type_ignores=[]), '<text modal>', 'exec'), scope)
    scene = NS(mixie_moodboard_textboxes=[NS(text='Text')])
    context = NS(window=NS(scene=scene))
    operator = NS(_tb_index=0, _scene_uid=12, _preview_scene=lambda: scene,
                  _move_to=Mock(), _cursor_view_coords=Mock(return_value=(35, 65)),
                  _discard_preview=Mock())
    return scope, context, operator, scope['bpy'].ops.mixie.moodboard_edit_textbox


@pytest.mark.parametrize('name', [
    'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'WHEELLEFTMOUSE', 'WHEELRIGHTMOUSE',
    'TRACKPADZOOM', 'TRACKPADPAN',
])
def test_navigation_passes_through_without_changing_draft(placement, name):
    scope, context, operator, editor = placement
    event = NS(type=name, value='NOTHING' if name.startswith('TRACKPAD') else 'PRESS')
    assert scope['modal'](operator, context, event) == {'PASS_THROUGH'}
    editor.assert_not_called()
    scope['end_preview'].assert_not_called()
    native = (NATIVE / 'mixie_moodboard_ops_textbox.cc').read_text(encoding='utf-8')
    navigation = native.split('if (ISTIMER(event->type)')[1].split('return OPERATOR_PASS_THROUGH')[0]
    assert {'TRACKPADPAN': 'MOUSEPAN', 'TRACKPADZOOM': 'MOUSEZOOM'}.get(name, name) in navigation


@pytest.mark.parametrize('button', ['LEFTMOUSE', 'RET', 'NUMPAD_ENTER'])
def test_place_starts_editing_on_the_same_press(placement, button):
    scope, context, operator, editor = placement
    event = NS(type=button, value='PRESS')
    assert scope['modal'](operator, context, event) == {'FINISHED'}
    if button == 'LEFTMOUSE':
        operator._move_to.assert_called_once_with(context.window.scene, 35, 65)
    scope['end_preview'].assert_called_once_with(
        context.window.scene, 'mixie_moodboard_textboxes', committed=True)
    assert operator._scene_uid is None
    editor.assert_called_once_with('INVOKE_DEFAULT', index=0)


@pytest.mark.parametrize('reason', ['removed', 'switched', 'ESC', 'RIGHTMOUSE'])
def test_no_stale_handoff(placement, reason):
    scope, context, operator, editor = placement
    if reason == 'removed':
        context.window.scene.mixie_moodboard_textboxes.clear()
    if reason == 'switched':
        context.window.scene = NS(mixie_moodboard_textboxes=[NS(text='Another tab')])
    event = NS(type=reason if reason.isupper() else 'LEFTMOUSE', value='PRESS')
    assert scope['modal'](operator, context, event) == {'CANCELLED'}
    operator._discard_preview.assert_called_once()
    editor.assert_not_called()


def test_editing_and_drawing_share_wrap_positions_and_selection():
    editor = (NATIVE / 'mixie_moodboard_ops_textbox.cc').read_text(encoding='utf-8')
    drawing = (NATIVE / 'mixie_draw_moodboard_textboxes.cc').read_text(encoding='utf-8')
    layout = (NATIVE / 'mixie_moodboard_textbox.cc').read_text(encoding='utf-8')
    assert 'moodboard_textbox_fit(box, text.c_str(), edit.initial)' in editor
    assert 'moodboard_textbox_place(&box, edit->initial)' in editor
    assert 'BLI_strncpy_utf8_rlen' in editor and 'BLI_str_cursor_step_utf8' in editor
    assert 'BLF_str_selection_boxes' in drawing and 'layout.cursor_x(' in drawing
    assert 'RNA_string_set' not in drawing and 'RNA_float_set' not in drawing
    assert 'ui::mixar_multiline_wrap' in layout
    assert 'BLF_str_offset_from_cursor_position' in layout
    assert 'TextboxLayout layout(' in drawing and 'TextboxLayout layout(' in editor


def test_text_resize_cancel_is_not_an_image_resize():
    resize = (NATIVE / 'mixie_moodboard_media_resize.cc').read_text(encoding='utf-8')
    modal = (NATIVE / 'mixie_moodboard_ops_select.cc').read_text(encoding='utf-8')
    assert 'moodboard_media_resize_restore(&scene_ptr, *move_data)' in modal
    assert 'data.element_type == MOODBOARD_ELEMENT_IMAGE && data.images.is_empty()' in resize
    assert 'apply_resize(scene, data, 1.0f, true)' in resize
    assert 'RNA_int_set(&item, "font_size"' in resize
    assert 'moodboard_textbox_place(&item, rect)' in resize
