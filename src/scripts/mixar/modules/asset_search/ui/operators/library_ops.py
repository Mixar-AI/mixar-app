# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Operators for the 'Libraries to Train' enrollment list.

Refresh rebuilds the WindowManager list from the registered asset libraries
(merging the persisted enrollment) and counts each library's asset-marked
datablocks. Counting opens every .blend metadata-only, so it runs on the
user's explicit Refresh, never on panel redraw.
"""

from mixar.modules.asset_search.core import library_scan

import bpy
from bpy.types import Operator

from mixar.config.logging_config import get_logger
from mixar.modules.asset_search.core import library_enrollment as enroll
from mixar.modules.common.i18n import rpt_

logger = get_logger(__name__)


_names_synced = False


def ensure_library_list_synced(context):
    """Once per session, populate the list with names (no scan) off the draw
    thread — so the panel shows libraries without a manual Refresh."""
    global _names_synced
    if _names_synced:
        return
    _names_synced = True

    def _do():
        try:
            rebuild_library_list(bpy.context)
        except Exception:
            logger.opt(exception=True).debug("[Enrollment] name sync failed")
        return None  # one-shot

    try:
        bpy.app.timers.register(_do, first_interval=0.0)
    except Exception:
        pass


def rebuild_library_list(context):
    """Sync WM.mixie_asset_libraries with the registered libraries + enrollment."""
    wm = context.window_manager
    coll = wm.mixie_asset_libraries
    enrolled = enroll.enrolled_names()

    enroll._SYNCING = True  # setting .enabled must not rewrite the config
    try:
        coll.clear()
        for lib in context.preferences.filepaths.asset_libraries:
            item = coll.add()
            item.name = lib.name
            item.path = lib.path
            item.enabled = lib.name in enrolled
            item.asset_count = -1
    finally:
        enroll._SYNCING = False

    for area in context.screen.areas:
        if area.type == 'FILE_BROWSER':
            area.tag_redraw()


class MIXIE_OT_refresh_libraries(Operator):
    """Rescan asset libraries and count their assets"""

    bl_idname = "mixie.refresh_libraries"
    bl_label = "Refresh Libraries"
    bl_description = (
        "Rescan the registered asset libraries and count the assets in each "
        "(reads every .blend once — may take a moment for large libraries)"
    )
    bl_options = {"REGISTER"}

    def execute(self, context):
        enroll.invalidate_cache()
        rebuild_library_list(context)
        self._scan = library_scan.start_scan(context, enrolled=False)
        wm = context.window_manager
        wm.mixie_counting_assets = True
        self._timer = wm.event_timer_add(0.1, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    @classmethod
    def poll(cls, context):
        return not context.window_manager.mixie_counting_assets

    def cancel(self, context):
        self._scan.cancelled.set()
        self._cleanup(context)

    def _cleanup(self, context):
        wm = context.window_manager
        wm.mixie_counting_assets = False
        if self._timer:
            wm.event_timer_remove(self._timer)
            self._timer = None
        for area in context.screen.areas:
            if area.type == 'FILE_BROWSER':
                area.tag_redraw()

    def modal(self, context, event):
        if event.type == 'ESC':
            self.cancel(context)
            return {"CANCELLED"}
        if event.type != 'TIMER':
            return {"PASS_THROUGH"}
        if not self._scan.done.is_set():
            return {"RUNNING_MODAL"}
        self._cleanup(context)
        if not self._scan.valid(context, enrolled=False):
            self.report({"WARNING"}, rpt_("Could not check status"))
            return {"CANCELLED"}
        for item in context.window_manager.mixie_asset_libraries:
            item.asset_count = self._scan.counts[item.name]
        n = len(context.window_manager.mixie_asset_libraries)
        if n == 1:
            self.report({"INFO"}, rpt_("Scanned {count} asset library").format(count=n))
        else:
            self.report({"INFO"}, rpt_("Scanned {count} asset libraries").format(count=n))
        return {"FINISHED"}


class MIXIE_OT_set_all_libraries(Operator):
    """Enable or disable every library for training at once"""

    bl_idname = "mixie.set_all_libraries"
    bl_label = "Set All Libraries"
    bl_options = {"REGISTER", "INTERNAL"}

    enable: bpy.props.BoolProperty(default=True)

    def execute(self, context):
        coll = context.window_manager.mixie_asset_libraries
        if not coll:
            rebuild_library_list(context)
            coll = context.window_manager.mixie_asset_libraries
        names = {item.name for item in coll}
        selected = names if self.enable else set()
        changed = selected != enroll.enrolled_names()
        enroll._write(selected)
        enroll.invalidate_cache()
        enroll._SYNCING = True
        try:
            for item in coll:
                item.enabled = self.enable
        finally:
            enroll._SYNCING = False
        if changed:
            from ..properties.training_props import enrollment_changed
            enrollment_changed(allow_empty=not selected)
        for area in context.screen.areas:
            if area.type == 'FILE_BROWSER':
                area.tag_redraw()
        return {"FINISHED"}


classes = (
    MIXIE_OT_refresh_libraries,
    MIXIE_OT_set_all_libraries,
)
