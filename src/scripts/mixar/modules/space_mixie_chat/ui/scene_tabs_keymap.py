# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene tab rail keymap (parallel scene tabs).

C registers the same items on the default keyconfig
(``view3d_scenes_drawer_keymap``), but a GUI keyconfig reload wipes that copy
and the user map never received the C items: a tab click would then do
nothing. The addon map is the binding that survives, exactly as the moodboard
drawer's ``keymap.py`` does.

- Scenes Drawer Grip (3D View, NAVIGATION_BAR region = the rail):
  LEFTMOUSE → click (a tab, its x, "+"; a double-click renames a tab);
  MOUSEMOVE → hover; wheel / trackpad pan → scroll.
"""

import bpy

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)

addon_keymaps = []


def _ensure(kc, name, space_type, region_type='WINDOW'):
    km = kc.keymaps.find(name=name, space_type=space_type, region_type=region_type)
    if km:
        return km
    return kc.keymaps.new(name=name, space_type=space_type, region_type=region_type)


def _add(km, idname, type, value, **extras):
    kmi = km.keymap_items.new(idname, type=type, value=value, head=True, **extras)
    addon_keymaps.append((km, kmi))
    return kmi


def register():
    if addon_keymaps:
        return
    wm = getattr(bpy.context, 'window_manager', None)
    if not wm:
        if not bpy.app.timers.is_registered(register):
            bpy.app.timers.register(register, first_interval=0.1)
        return
    kc = wm.keyconfigs.addon
    if not kc:
        return
    grip = _ensure(kc, 'Scenes Drawer Grip', 'VIEW_3D', 'NAVIGATION_BAR')
    _add(grip, 'view3d.scenes_drawer_hover', 'MOUSEMOVE', 'ANY')
    _add(grip, 'view3d.scenes_drawer_click', 'LEFTMOUSE', 'PRESS', any=True)
    _add(grip, 'view3d.scenes_drawer_click', 'LEFTMOUSE', 'DOUBLE_CLICK', any=True)
    # Wheel notches and the trackpad pan scroll the tabs; the operator passes
    # the event through when nothing overflows. 'TRACKPADPAN' is the Python
    # name of the C MOUSEPAN event in 5.2 (see agent_panel/ui/keymap.py).
    _add(grip, 'view3d.scenes_drawer_scroll', 'WHEELDOWNMOUSE', 'PRESS').properties.delta = 1
    _add(grip, 'view3d.scenes_drawer_scroll', 'WHEELUPMOUSE', 'PRESS').properties.delta = -1
    _add(grip, 'view3d.scenes_drawer_scroll', 'TRACKPADPAN', 'ANY')
    # Undo / redo are held while an agent works in any tab: a window modal, not
    # a keymap item (the stock Screen binding would run first). Its tick lives
    # here so it starts with the rest of the scene-tab wiring.
    from .operators.undo_ops import ensure_shield_timer, install_edit_menu_hold
    ensure_shield_timer()
    install_edit_menu_hold()
    logger.debug("Scene tab rail keymap registered (%d items)", len(addon_keymaps))


def unregister():
    try:
        from .operators.undo_ops import stop_shield_timer, uninstall_edit_menu_hold
        stop_shield_timer()
        uninstall_edit_menu_hold()
    except Exception:  # noqa: BLE001
        pass
    for km, kmi in addon_keymaps:
        try:
            km.keymap_items.remove(kmi)
        except Exception:  # noqa: BLE001
            pass
    addon_keymaps.clear()
