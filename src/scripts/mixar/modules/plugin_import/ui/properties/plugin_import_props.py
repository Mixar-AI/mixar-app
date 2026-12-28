# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""WindowManager-attached state for the previous-Blender-settings import.

Transient session state (what to import, a scan result, the checkboxes),
so it lives on WindowManager — it must not persist in the .blend or take
part in undo.
"""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

from ...core import version_choice


class MixiePluginItem(PropertyGroup):
    """One discovered plugin row in the import checklist."""

    name: StringProperty(name="Name", default="")
    label: StringProperty(name="Label", default="")
    kind: StringProperty(name="Kind", default="")  # 'addon' | 'extension'
    source_version: StringProperty(default="")
    enable: BoolProperty(
        name="Enable",
        description="Enable this plugin in Mixar after importing it",
        default=True,
    )
    status: StringProperty(name="Status", default="")


class MixiePluginImportState(PropertyGroup):
    """Choices, scan results and summary for the settings-import panel."""

    import_addons: BoolProperty(
        name="Add-ons",
        description="Import add-ons and extensions from every Blender version",
        default=True,
    )
    import_keymaps: BoolProperty(
        name="Keymaps",
        description="Import your base keymap, its options and every shortcut you changed",
        default=True,
    )
    # Off by default: it replaces the Mixar look, which nobody expects from
    # asking for their add-ons.
    import_theme: BoolProperty(
        name="Theme",
        description="Replace the interface colors with those of your Blender theme. "
                    "Apply Mixar Forest under Themes brings the Mixar colors back",
        default=False,
    )
    settings_version: EnumProperty(
        name="From",
        description="The Blender version keymaps and theme are taken from",
        items=version_choice.items,
    )
    running: BoolProperty(default=False)

    # The versions the rows come from ("5.3, 3.6"), or every version found
    # when none has a plugin.
    source_version: StringProperty(name="Blender Version", default="")
    source_path: StringProperty(name="Source Path", default="")
    scanned: BoolProperty(default=False)
    scanning: BoolProperty(default=False)
    plugins: CollectionProperty(type=MixiePluginItem)
    active_index: IntProperty(default=0)
    last_summary: StringProperty(default="")

    # Collapse state for the Preferences > Add-ons section. That host has
    # HIDE_HEADER, so the section draws its own disclosure triangle off
    # this flag instead of getting a real panel header.
    show_panel: BoolProperty(
        name="Show Previous Blender Settings",
        description="Expand the section that imports previous Blender settings",
        default=True,
    )
    show_addon_list: BoolProperty(
        name="Choose Add-ons",
        description="Pick which add-ons are enabled instead of taking all of them",
        default=False,
    )


classes = (
    MixiePluginItem,
    MixiePluginImportState,
)


def register():
    from bpy.utils import register_class

    for cls in classes:
        register_class(cls)
    bpy.types.WindowManager.mixie_plugin_import = bpy.props.PointerProperty(
        type=MixiePluginImportState
    )


def unregister():
    from bpy.utils import unregister_class

    if hasattr(bpy.types.WindowManager, "mixie_plugin_import"):
        del bpy.types.WindowManager.mixie_plugin_import
    for cls in reversed(classes):
        unregister_class(cls)
