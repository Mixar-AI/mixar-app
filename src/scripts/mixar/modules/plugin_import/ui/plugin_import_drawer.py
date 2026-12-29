# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Drawing code for importing previous Blender settings.

Three ticks and one button; the add-on checklist is optional and folded away.
Preferences > Add-ons is its only host; the first-launch splash draws a short
form (``first_run_drawer``). It stays a standalone drawer because the panel reaches it through a
``prepend`` hook onto an upstream class and has no body of its own.
"""

from __future__ import annotations

import bpy

from mixar.modules.common.i18n import iface_

from ..constants import KIND_EXTENSION
from ..core import report, version_choice


def _redraw_soon() -> None:
    """Called on the listing thread: redraw from the main one."""
    bpy.app.timers.register(report.redraw_preferences, first_interval=0.0)


def draw_plugin_import(layout, context) -> None:
    """Render the choices, the button and the last result into ``layout``."""
    state = context.window_manager.mixie_plugin_import
    version_choice.ensure_listed(_redraw_soon)

    layout.label(text="Bring your setup from the Blender versions on this computer into Mixar.")

    choices = layout.column()
    choices.enabled = not (state.running or state.scanning)
    row = choices.row()
    row.prop(state, "import_addons")
    row.prop(state, "import_keymaps")
    row.prop(state, "import_theme")

    if state.import_keymaps or state.import_theme:
        if version_choice.available():
            row = choices.row(align=True)
            row.label(text="Take keymaps and theme from:")
            row.prop(state, "settings_version", text="")
        else:
            choices.label(text="No saved Blender preferences found", icon="INFO")
    if state.import_addons:
        _draw_addon_choice(choices, state)

    button = layout.row()
    button.scale_y = 1.3
    button.operator(
        "mixie.import_blender_settings",
        text="Importing..." if state.running else "Import Previous Blender Settings",
        icon="IMPORT",
    )
    _draw_summary(layout, state)


def _draw_addon_choice(layout, state) -> None:
    row = layout.row(align=True)
    row.alignment = "LEFT"
    row.prop(state, "show_addon_list", emboss=False,
             icon="TRIA_DOWN" if state.show_addon_list else "TRIA_RIGHT")
    if not state.show_addon_list:
        return

    layout.operator("mixie.scan_blender_plugins", text="Scan for Blender Plugins", icon="VIEWZOOM")
    if not state.scanned:
        return
    box = layout.box()
    if not len(state.plugins):
        box.label(
            text=iface_("No user plugins found in Blender {version}.").format(
                version=state.source_version),
            icon="INFO", translate=False,
        )
        box.label(text=state.source_path, translate=False)
        return

    header = box.row(align=True)
    header.label(
        text=iface_("From Blender {version}  ({count} found)").format(
            version=state.source_version, count=len(state.plugins)),
        icon="BLENDER", translate=False,
    )
    extensions = sum(item.kind == KIND_EXTENSION for item in state.plugins)
    sub = header.row(align=True)
    sub.alignment = "RIGHT"
    sub.label(text=iface_("{extensions} ext · {addons} add-on").format(
        extensions=extensions, addons=len(state.plugins) - extensions), translate=False)

    row = box.row(align=True)
    row.label(text="Enable after import:")
    row.operator("mixie.plugin_import_select", text="All").select = True
    row.operator("mixie.plugin_import_select", text="None").select = False

    box.template_list(
        "MIXIE_UL_blender_plugins", "", state, "plugins", state, "active_index", rows=10,
    )
    box.label(text="All listed plugins are copied in; ticked ones are enabled.")


def _draw_summary(layout, state) -> None:
    if not state.last_summary:
        return
    col = layout.column(align=True)
    for i, line in enumerate(state.last_summary.split("\n")):
        col.label(text=line, icon="INFO" if i == 0 else "BLANK1", translate=False)
