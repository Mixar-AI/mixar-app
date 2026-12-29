# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""The Zen drawer can be the first and only host of the Mixie keymap."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mixar.modules.moodboard.ui import keymap


EDIT_KEYS = {
    'mixie.moodboard_box_select': ('B', ''),
    'mixie.moodboard_crop_tool': ('C', ''),
    'mixie.moodboard_box_mask_tool': ('M', ''),
    'mixie.moodboard_lasso_tool': ('L', ''),
    'mixie.moodboard_cancel_tool': ('ESC', ''),
    'mixie.moodboard_duplicate': ('D', 'shift'),
    'mixie.moodboard_grab': ('G', ''),
    'mixie.rotate_images': ('R', ''),
    'mixie.moodboard_scale': ('S', ''),
}


@pytest.mark.parametrize('command', ['ctrl', 'oskey'])
def test_canvas_shortcuts_register_once_in_the_shared_map(monkeypatch, command):
    bpy = Mock()
    maps = bpy.context.window_manager.keyconfigs.addon.keymaps
    maps.find.return_value = None

    def new_map(name, space_type, region_type='WINDOW'):
        def bind(idname, type, value, **kwargs):
            mods = [k for k in ('ctrl', 'oskey', 'shift', 'alt') if kwargs.get(k)]
            return SimpleNamespace(idname=idname, key=(type, '+'.join(mods)),
                                   value=value, properties=SimpleNamespace())

        return SimpleNamespace(owner=(name, space_type, region_type),
                               keymap_items=SimpleNamespace(new=bind, remove=Mock()))

    maps.new.side_effect = new_map
    monkeypatch.setattr(keymap, 'bpy', bpy)
    monkeypatch.setattr(keymap, 'addon_keymaps', [])
    monkeypatch.setattr(keymap, 'get_keymap_modifier', lambda: {command: True})
    expected = dict(EDIT_KEYS)
    expected['mixie.moodboard_add_textbox'] = ('T', command)
    expected['mixie.moodboard_add_image'] = ('I', command)
    keymap.register()
    keymap.register()  # An auto-discovery retry must not double-bind.
    actual = [(km.owner, item.idname, item.key, item.value)
              for km, item in keymap.addon_keymaps if item.idname in expected]
    owner = ('Mixie', 'MIXIE', 'WINDOW')
    assert sorted(actual) == sorted((owner, op, key, 'PRESS') for op, key in expected.items())
    # Blender prepends addon items when composing the active user map.
    assert [item.idname for km, item in reversed(keymap.addon_keymaps)
            if km.owner == owner and item.key == ('ESC', '')] == [
        'mixie.moodboard_annotation_exit', 'mixie.moodboard_cancel_tool',
    ]
    keymap.unregister()
    assert not keymap.addon_keymaps


def test_editor_init_does_not_duplicate_shared_shortcuts():
    root = Path(__file__).resolve().parents[2]
    source = (root / 'src/source/blender/editors/space_mixie/space_mixie.cc').read_text(
        encoding='utf-8')
    for op in (*EDIT_KEYS, 'mixie.moodboard_add_textbox', 'mixie.moodboard_add_image'):
        native = op.replace('mixie.', 'MIXIE_OT_')
        assert f'WM_keymap_add_item(keymap, "{op}"' not in source
        assert f'WM_keymap_add_item(keymap, "{native}"' not in source


def test_box_selection_receives_begin_and_release_before_an_editor_is_open():
    root = Path(__file__).resolve().parents[2] / 'src/source/blender/editors/space_mixie'
    source = (root / 'space_mixie.cc').read_text(encoding='utf-8')
    setup = source.split('static void mixie_keymap(wmKeyConfig *keyconf)\n{', 1)[1].split('\n}', 1)[0]
    assert 'WM_modalkeymap_find(keyconf, "Gesture Box")' in setup
    assert 'WM_modalkeymap_assign(box, "MIXIE_OT_moodboard_box_select")' in setup
    assert 'st->keymap = mixie_keymap;' in source
    selection = (root / 'mixie_moodboard_ops_box_select.cc').read_text(encoding='utf-8')
    assert 'WM_gesture_box_modal(C, op, event)' in selection
