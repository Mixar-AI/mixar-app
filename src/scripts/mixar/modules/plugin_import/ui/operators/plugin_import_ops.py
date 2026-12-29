# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Operators for importing the user's previous Blender settings.

- ``mixie.scan_blender_plugins`` — populate the checklist with the user
  plugins of every installed vanilla Blender version.
- ``mixie.plugin_import_select`` — tick / untick every row.
- ``mixie.import_blender_settings`` — import the ticked parts (add-ons,
  keymaps, theme) in the background; a toast reports the outcome.
"""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty
from bpy.types import Operator

from mixar.modules.common.i18n import rpt_
from mixar.modules.common.utils.threads import submit_refresh

from ...core import report, settings_job, version_choice
from ...core.source_select import scan_sources


def _state(context):
    return getattr(context.window_manager, "mixie_plugin_import", None)


class MIXIE_OT_scan_blender_plugins(Operator):
    bl_idname = "mixie.scan_blender_plugins"
    bl_label = "Scan for Blender Plugins"
    bl_description = (
        "List the user-installed add-ons and extensions "
        "of every Blender version on this computer"
    )
    bl_options = {"REGISTER", "INTERNAL"}

    @classmethod
    def poll(cls, context):
        state = _state(context)
        return bool(state and not (state.scanning or state.running))

    def execute(self, context):
        state = _state(context)
        # Background callers have no event loop to deliver the checklist.
        if bpy.app.background:
            self._populate(state, scan_sources())
            return {"FINISHED"} if state.scanned else {"CANCELLED"}

        # Reading a manifest for every extension can involve a network home.
        future = submit_refresh(scan_sources)
        if future is None:
            self.report({"ERROR"}, "Plugin import state unavailable")
            return {"CANCELLED"}
        state.scanning = True

        def finish():
            if not future.done():
                return 0.1
            current = _state(bpy.context)
            if current is not None and current.scanning:
                current.scanning = False
                if not current.running and not future.cancelled():
                    MIXIE_OT_scan_blender_plugins._populate(current, future.result())
                report.redraw_preferences()
            return None

        # A file load can keep the WindowManager (including scanning) but
        # drop ordinary timers. Always clear the flag on the surviving state.
        bpy.app.timers.register(finish, first_interval=0.05, persistent=True)
        return {"FINISHED"}

    @staticmethod
    def _populate(state, scan):
        state.plugins.clear()
        state.scanned = scan is not None
        if scan is None:
            state.last_summary = rpt_("No Blender installation found to import plugins from")
            return

        version = ", ".join(scan.plugin_versions or scan.versions)

        for info in scan.plugins:
            item = state.plugins.add()
            item.name = info.name
            item.label = info.label
            item.kind = info.kind
            item.source_version = info.source_version
            item.enable = True
            item.status = ""
        state.source_version = version
        state.source_path = str(scan.path)
        state.active_index = 0
        state.last_summary = rpt_("Found {count} plugin(s) in Blender {version}").format(
            count=len(scan.plugins), version=version)


class MIXIE_OT_plugin_import_select(Operator):
    bl_idname = "mixie.plugin_import_select"
    bl_label = "Select Plugins"
    bl_description = "Tick or untick every plugin in the list"
    bl_options = {"REGISTER", "INTERNAL"}

    select: BoolProperty(default=True)

    def execute(self, context):
        state = _state(context)
        if state is not None:
            for item in state.plugins:
                item.enable = self.select
        return {"FINISHED"}


class MIXIE_OT_import_blender_settings(Operator):
    bl_idname = "mixie.import_blender_settings"
    bl_label = "Import Previous Blender Settings"
    bl_description = (
        "Bring the ticked settings from the Blender versions on this computer into Mixar"
    )
    bl_options = {"REGISTER", "INTERNAL"}

    @classmethod
    def poll(cls, context):
        state = _state(context)
        return bool(state and not state.running and not state.scanning
                    and (state.import_addons or state.import_keymaps or state.import_theme))

    def execute(self, context):
        state = _state(context)
        version = state.settings_version
        job = settings_job.SettingsImport(
            addons=state.import_addons, keymaps=state.import_keymaps, theme=state.import_theme,
            version="" if version == version_choice.NONE else version,
            # Without a list to tick, everything that is found comes along.
            selection=({item.name: item.enable for item in state.plugins}
                       if state.scanned and len(state.plugins) else None),
        )
        error = settings_job.start(job, report.publish)
        if error:
            self.report({"WARNING"}, rpt_(error))
            return {"CANCELLED"}
        report.mark_running()
        return {"FINISHED"}


classes = (
    MIXIE_OT_scan_blender_plugins,
    MIXIE_OT_plugin_import_select,
    MIXIE_OT_import_blender_settings,
)
