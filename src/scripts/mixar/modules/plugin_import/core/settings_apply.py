# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Put imported keymaps and themes into the running app. Main thread only."""

from __future__ import annotations

import shutil
from pathlib import Path

import bpy

from mixar.config.logging_config import get_logger

from ..constants import DEFAULT_KEYCONFIG, KEYCONFIG_PRESETS_SUBDIR
from . import keymap_data, theme_data

logger = get_logger(__name__)


def _activate_preset(name: str, version_dir: Path) -> bool:
    """Switch to the base keymap the user had (Blender, Industry Compatible,
    or one of their own, which is copied in first)."""
    keyconfigs = bpy.context.window_manager.keyconfigs
    if keyconfigs.active is not None and keyconfigs.active.name == name:
        return True
    path = bpy.utils.preset_find(name, "keyconfig")
    if not path:
        source = version_dir / KEYCONFIG_PRESETS_SUBDIR / f"{name}.py"
        folder = bpy.utils.user_resource("SCRIPTS", path="presets/keyconfig", create=True)
        if not folder or not source.is_file():
            return False
        path = str(Path(folder) / source.name)
        shutil.copyfile(source, path)
    return bool(bpy.utils.keyconfig_set(path))


def apply_keymaps(data: dict, version_dir: Path) -> dict:
    """Base keymap, its options (select button, spacebar...), then every
    shortcut the user changed. Mixar's own shortcuts are not touched."""
    name = data["preset"]
    has_preset = _activate_preset(name, version_dir)
    if not has_preset:
        logger.warning("Base keymap %s could not be activated", name)
    keyconfigs = bpy.context.window_manager.keyconfigs
    options = data["options"] if has_preset else {}
    preferences = getattr(keyconfigs.active, "preferences", None)
    changed_options = 0
    if preferences is not None:
        current = keymap_data.props_to_data(preferences)
        for key, value in options.items():
            if current.get(key) != value:
                keymap_data.set_option(preferences, key, value)
                changed_options += 1
    keyconfigs.update()
    counts = keymap_data.apply_changes(keyconfigs, data["keymaps"])
    keyconfigs.update()
    return {**counts, "options": changed_options,
            "preset": name if has_preset else DEFAULT_KEYCONFIG,
            "custom": bool(data["keymaps"] or data["options"] or name != DEFAULT_KEYCONFIG)}


def apply_theme(data: dict) -> dict:
    count = theme_data.apply_theme(bpy.context.preferences.themes[0], data["values"])
    return {"values": count, "partial": data["partial"]}
