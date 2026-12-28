# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Runs in a background Mixar: old preferences in, plain JSON out.

``prefs_worker.py`` starts it with a throwaway profile whose preferences are a
copy of the old ones. The app has loaded and upgraded them by the time this
runs, and nothing here can touch the user's Mixar or Blender. The user's own
add-ons are not in that profile, so none of them runs.

The result is rewritten after each part: a crash in one step must not
lose the other.
"""

import importlib.util
import json
import sys
import traceback
from pathlib import Path

import bpy

_HERE = Path(__file__).resolve().parent


def _load(name):
    """The sibling module by path, whatever package state this process has."""
    spec = importlib.util.spec_from_file_location(f"_mixar_prefs_{name}", _HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _read_keymaps():
    keymap_data = _load("keymap_data")
    bpy.utils.keyconfig_init()    # background Blender leaves keymaps empty
    keyconfigs = bpy.context.window_manager.keyconfigs
    keyconfigs.update()
    active = keyconfigs.active
    return {
        "preset": active.name,
        "options": keymap_data.props_to_data(active.preferences),
        "keymaps": keymap_data.changes_to_data(keyconfigs),
    }


def _read_theme():
    values = _load("theme_data").theme_to_data(bpy.context.preferences.themes[0])
    return {"values": values, "partial": False}


def main(plan_path):
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    result = {}

    def step(name, read):
        try:
            result[name] = read()
        except Exception:  # noqa: BLE001 - reported to the app, per part
            result[name] = {"error": traceback.format_exc()}
        Path(plan["result"]).write_text(json.dumps(result), encoding="utf-8")

    loaded = Path(bpy.utils.user_resource("CONFIG"))
    if loaded.resolve() != Path(plan["userpref"]).parent.resolve():
        raise SystemExit(f"These are not the old preferences: {loaded}")
    if plan["keymaps"]:
        step("keymaps", _read_keymaps)
    if plan["theme"]:
        step("theme", _read_theme)


if __name__ == "__main__":
    main(sys.argv[-1])
