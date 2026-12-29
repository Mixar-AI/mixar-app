# SPDX-FileCopyrightText: 2024 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""UI update handlers for Mixar layers system

Since Properties panels have read-only context during draw, we use:
1. Depsgraph handlers to detect backend changes
2. msgbus subscriptions to monitor property changes
3. Timers to trigger UI updates outside of draw context
"""

import re
import threading

import bpy
from bpy import msgbus
from bpy.app.handlers import persistent
from bpy.types import (NodeSocketVectorEuler, NodeSocketVectorTranslation, NodeSocketVectorXYZ,
                       Object, ShaderNodeMapping)

from .ui_refresh import simple_update_mixar_tree_ui
from ..operators.operators_helper_layer import refresh_active_paint_uv
from ...core.element.update_uv import remove_temp_uv
from ...core.element.uv_helpers.uv_temp import restore_previous_paint_uv
from ...core.lib.lib import STRAIGHT_OVER
from ...core.node.node_utils import get_active_mpaint_node
from .....config.logging_config import get_logger

logger = get_logger(__name__)


_needs_update = False

# State tracking for targeted depsgraph handler
_prev_active_object_name = ""
_prev_material_slots_count = 0


def mark_ui_needs_update():
    """Mark that UI needs update - safe to call from anywhere"""
    global _needs_update
    _needs_update = True
    if threading.current_thread() is not threading.main_thread():
        return  # picked up by the hydration tick
    if not bpy.app.timers.is_registered(_ui_update_timer):
        bpy.app.timers.register(_ui_update_timer, first_interval=0.01)


def _ui_update_timer():
    """Timer function that runs UI updates outside of draw context"""
    global _needs_update

    _hydrate_new_scenes()

    if not _needs_update:
        return None

    # Import here to avoid circular imports

    try:
        context = bpy.context
        # Only update if we have a valid context
        wm = getattr(context, 'window_manager', None)
        if context and context.scene and wm:
            # Check if mixar_ui exists
            if hasattr(wm, 'mixar_ui'):
                mixar_ui = wm.mixar_ui

                # Only proceed if an update is actually needed
                if mixar_ui.needs_ui_refresh or _needs_update:
                    simple_update_mixar_tree_ui(context)
                    mixar_ui.needs_ui_refresh = False
                    _needs_update = False
    except KeyboardInterrupt:
        # Gracefully stop the timer on shutdown
        return None
    except BaseException as e:
        # Catch all exceptions including SystemExit - don't break Blender
        logger.error("Mixar UI update error: %s", e)

    return 0.1 if _needs_update else None


def _poll_hydration():
    if _needs_update:
        mark_ui_needs_update()
    else:
        _hydrate_new_scenes()
    return 0.5


def _hydrate_new_scenes():
    """Give scenes created since the last load (scene tabs) the saved prefs."""
    try:
        from ...utils.preferences_config import hydrate_new_scenes
        hydrate_new_scenes()
    except Exception as exc:
        logger.debug("Mixar Paint preference hydration skipped: %s", exc)


def _restore_preferences(reason):
    """Load the saved prefs into every scene and migrate the projects root."""
    try:
        from ...utils.preferences_config import (
            hydrate_new_scenes,
            load_preferences,
            migrate_addon_projects_dir,
            reset_hydration,
        )
        reset_hydration()
        load_preferences()
        hydrate_new_scenes()
        migrate_addon_projects_dir()
    except Exception as exc:
        logger.warning("Failed to load Mixar Paint preferences %s: %s", reason, exc)


@persistent
def on_depsgraph_update_post(scene, depsgraph):
    """Handler for depsgraph updates - detects backend changes

    This is called after any scene changes. We check if Mixar-relevant
    data has changed (materials, nodes, etc.) and request UI refresh.
    """
    # Check if any updates affect Mixar
    for update in depsgraph.updates:
        # Check for material or node tree changes
        if update.id.bl_rtype in {'MATERIAL', 'NODETREE', 'OBJECT'}:
            mark_ui_needs_update()
            break


@persistent
def on_depsgraph_update_post_targeted(scene, depsgraph):
    """Targeted depsgraph handler for object/material changes only.

    Unlike on_depsgraph_update_post which iterates over all updates,
    this handler only checks if the active object or its material slots
    have changed. This is much more lightweight and catches:
    - Model imports (new objects get auto-selected)
    - Object selection changes
    - Material slot additions/removals
    """
    global _prev_active_object_name, _prev_material_slots_count

    try:
        # ViewLayer.update() can evaluate a different layer from the window's.
        # Avoid screen_ctx_active_object while that window is switching layers.
        layer = depsgraph.view_layer
        if layer is None:
            return
        obj = layer.objects.active
        current_name = obj.name if obj else ""
        current_slots = len(obj.material_slots) if obj else 0

        if (current_name != _prev_active_object_name or
                current_slots != _prev_material_slots_count):
            _prev_active_object_name = current_name
            _prev_material_slots_count = current_slots
            mark_ui_needs_update()
            # Force redraw of Texture Sets space and other relevant areas
            _tag_texture_sets_redraw()
    except Exception:
        pass  # Ignore errors during context access


def _tag_texture_sets_redraw():
    """Tag Texture Sets space regions for redraw.

    Blender doesn't automatically redraw custom space types on depsgraph
    updates, so we need to manually tag them for redraw.
    """
    try:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == 'TEXTURE_SETS':
                    area.tag_redraw()
    except Exception:
        pass  # Ignore errors if context is invalid


_ALPHA_COPY = re.compile(re.escape(STRAIGHT_OVER) + r"_Copy(?:\.\d+)?")


def _repair_alpha_copy(tree):
    """Recognize only the old, overwritten copy of lib.blend's colour group."""
    mixes = [n for n in tree.nodes if n.type in {"MIX", "MIX_RGB"}]
    if len(mixes) != 5:
        return
    by_label = {n.label: n for n in mixes}
    if {label: n.blend_type for label, n in by_label.items()} != {
        "* src1": "MULTIPLY", "t * src2": "MIX", "": "MIX",
        "Divide (Clamped)": "MIX", "Clamp Switch": "MIX",
    }:
        return
    by_label["t * src2"].blend_type = "MULTIPLY"
    by_label[""].blend_type = "DIVIDE"
    by_label["Divide (Clamped)"].blend_type = "DIVIDE"


def _resume_paint_updates():
    """Switch layer updates back on in the loaded file.

    ``halt_update`` is saved with the file, so a project saved after an
    operation failed half way would ignore every layer change for good.
    """
    for tree in bpy.data.node_groups:
        if tree.library:
            continue
        if _ALPHA_COPY.fullmatch(tree.name):
            _repair_alpha_copy(tree)
        mp = getattr(tree, "mp", None)
        if mp and mp.halt_update:
            mp.halt_update = False
            logger.info("Layer updates were off in %s, switched them on", tree.name)


def _on_mode_change(select=False):
    obj = bpy.context.active_object
    painting = obj and obj.type == 'MESH' and obj.mode == 'TEXTURE_PAINT'
    node = get_active_mpaint_node() if painting else None
    paint = bpy.context.scene.tool_settings.image_paint
    restore_previous_paint_uv(obj)
    if node or (painting and select and not obj.active_material and paint.mode == 'IMAGE'):
        refresh_active_paint_uv(obj, node.node_tree.mp if node else None, select=select)
    elif obj and obj.type == 'MESH':
        remove_temp_uv(obj)


def _schedule_paint_uv_check():
    # Undo and file load can restore a mode without publishing it. Wait for Blender
    # to finish restoring the scene before touching the mesh.
    if not bpy.app.timers.is_registered(_on_mode_change):
        bpy.app.timers.register(_on_mode_change)


def _subscribe_paint_mode():
    msgbus.clear_by_owner(_on_mode_change)
    # The Transform panel edits the Mapping sockets directly.
    for key in ((Object, "mode"), (Object, "active_material_index"),
                (ShaderNodeMapping, "vector_type"), (NodeSocketVectorTranslation, "default_value"),
                (NodeSocketVectorEuler, "default_value"), (NodeSocketVectorXYZ, "default_value")):
        msgbus.subscribe_rna(key=key, owner=_on_mode_change, args=(key[1] == "active_material_index",),
                             notify=_on_mode_change)
    _schedule_paint_uv_check()


@persistent
def on_load_post(dummy):
    """Handler for file load - refresh UI and restore preferences after loading"""
    global _prev_active_object_name, _prev_material_slots_count
    _prev_active_object_name = ""
    _prev_material_slots_count = 0
    _subscribe_paint_mode()
    _resume_paint_updates()
    mark_ui_needs_update()

    # Restore persisted preferences into every scene of the loaded file so
    # that user settings are not lost when switching .blend files.
    _restore_preferences("on file load")


@persistent
def on_undo_post(dummy):
    """Handler for undo - refresh UI after undo"""
    _schedule_paint_uv_check()
    mark_ui_needs_update()


@persistent
def on_redo_post(dummy):
    """Handler for redo - refresh UI after redo"""
    _schedule_paint_uv_check()
    mark_ui_needs_update()


def register():
    """Register UI update handlers.

    This function is idempotent - safe to call multiple times.
    """

    # Register depsgraph handler (commented out for now - too aggressive)
    # bpy.app.handlers.depsgraph_update_post.append(on_depsgraph_update_post)

    # Register targeted depsgraph handler (lightweight - only tracks object/material changes)
    if on_depsgraph_update_post_targeted not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(on_depsgraph_update_post_targeted)

    # Register file handlers (only if not already registered)
    if on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(on_load_post)
        _subscribe_paint_mode()
        # Opening a project at launch can finish before the deferred UI batch
        # reaches this module. Repair that file once, when we first subscribe.
        _resume_paint_updates()
    if on_undo_post not in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.append(on_undo_post)
    if on_redo_post not in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.append(on_redo_post)

    # Scene creation can leave the active object and slots unchanged.
    if not bpy.app.timers.is_registered(_poll_hydration):
        bpy.app.timers.register(_poll_hydration, first_interval=0.5, persistent=True)

    # Load persisted preferences into every scene at startup so that
    # settings are immediately available without requiring a file reload.
    _restore_preferences("at startup")


def unregister():
    """Unregister UI update handlers"""

    msgbus.clear_by_owner(_on_mode_change)

    # Unregister depsgraph handler
    # if on_depsgraph_update_post in bpy.app.handlers.depsgraph_update_post:
    #     bpy.app.handlers.depsgraph_update_post.remove(on_depsgraph_update_post)

    # Unregister targeted depsgraph handler
    if on_depsgraph_update_post_targeted in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(on_depsgraph_update_post_targeted)

    # Unregister file handlers
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)

    if on_undo_post in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.remove(on_undo_post)

    if on_redo_post in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.remove(on_redo_post)

    # Unregister timer
    for callback in (_ui_update_timer, _poll_hydration, _on_mode_change):
        if bpy.app.timers.is_registered(callback):
            bpy.app.timers.unregister(callback)
