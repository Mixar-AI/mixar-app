# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The import offer on the first-launch splash (``bootstrap/splash_quick_setup``).

The short form of the Preferences section: what was found, the ticks and one
button that also moves on. Drawn only when an earlier Blender has something to
bring, and only the parts it has.
"""

from __future__ import annotations

from mixar.modules.common.i18n import iface_

from ..core import first_run


def draw_first_run(layout, context) -> bool:
    """Draw the offer; ``False`` when there is nothing to offer."""
    state = getattr(context.window_manager, "mixie_plugin_import", None)
    found = first_run.offer() if state is not None else None
    if found is None:
        return False

    layout = layout.column()
    layout.use_property_split = False
    layout.label(
        text=iface_("Bring your setup from Blender {versions}").format(
            versions=", ".join(found.versions)),
        icon="IMPORT", translate=False,
    )
    ticks = layout.row()
    if found.addons:
        ticks.prop(state, "import_addons", translate=False,
                   text=iface_("Add-ons ({count})").format(count=found.addons))
    if found.preferences:
        ticks.prop(state, "import_keymaps")
        ticks.prop(state, "import_theme")
        if len(found.preferences) > 1 and (state.import_keymaps or state.import_theme):
            row = layout.row(align=True)
            row.label(text="Take keymaps and theme from:")
            row.prop(state, "settings_version", text="")

    layout.separator()
    button = layout.row()
    button.scale_y = 1.2
    button.operator("mixie.quick_setup_import", text="Import and Continue")
    return True
