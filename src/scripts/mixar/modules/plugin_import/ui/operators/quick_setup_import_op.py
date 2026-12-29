# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``mixie.quick_setup_import``: the first-launch splash's import button.

It starts the import in the background and does what Continue does, so nobody
waits on the splash. Registered with the splash, before UI discovery: imports
stay inside the methods to keep that cheap on every launch.
"""

from __future__ import annotations

import bpy
from bpy.types import Operator

from mixar.modules.common.i18n import rpt_


class MIXIE_OT_quick_setup_import(Operator):
    bl_idname = "mixie.quick_setup_import"
    bl_label = "Import and Continue"
    bl_description = (
        "Bring the ticked settings from your earlier Blender versions into Mixar "
        "in the background, and continue"
    )
    bl_options = {"REGISTER", "INTERNAL"}

    @classmethod
    def poll(cls, context):
        from mixar.modules.plugin_import.core import first_run

        state = getattr(context.window_manager, "mixie_plugin_import", None)
        return bool(state and not state.running and any(first_run.chosen_parts(state).values()))

    def execute(self, context):
        from mixar.modules.plugin_import.core import first_run, report, settings_job, version_choice

        state = context.window_manager.mixie_plugin_import
        version = state.settings_version
        error = settings_job.start(
            settings_job.SettingsImport(
                **first_run.chosen_parts(state),
                version="" if version == version_choice.NONE else version),
            report.publish)
        if error:
            self.report({"WARNING"}, rpt_(error))
            return {"CANCELLED"}
        report.mark_running()
        # Saved preferences are what ends Quick Setup.
        bpy.ops.wm.save_userpref()
        return {"FINISHED"}


classes = (MIXIE_OT_quick_setup_import,)
