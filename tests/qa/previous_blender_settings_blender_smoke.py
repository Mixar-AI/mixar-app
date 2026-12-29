# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless proof of "Import Previous Blender Settings": add-ons from EVERY
installed Blender version, plus the keymaps and theme of an old one, through
the real operator, the real background reader and real enabling.

Run inside the built app against a throwaway profile (the import saves user
preferences, so the script stops unless the app really uses that profile)::

    MIXAR_USER_RESOURCES=$(mktemp -d) \\
        <Mixar.app>/Contents/MacOS/Mixar -b --factory-startup \\
        --python-exit-code 1 --python tests/qa/previous_blender_settings_blender_smoke.py

Use the real app, never ``pip install bpy``: that one names its preferences
file differently and has no 3D mouse code, which hid two bugs that made every
keymap and theme import fail in Mixar. Without a build at hand, copy ``src/scripts/mixar``
over ``5.3/scripts/mixar`` of an unpacked Linux release of the same version.

The fake machine has Blender 5.3 (one extension), 5.1 (opened once, empty),
4.2 (one extension), 3.6 and 3.4 (legacy add-ons, one of them in both and one
that needs an API Blender removed). 3.6 also has preferences: a genuine file
saved by Blender 3.0.1 with a light theme, right-click select and changed,
added, disabled and deleted shortcuts. The ``src/`` modules are used, not the
bundle's copies. Prints one ``__RESULT__`` JSON line.
"""

import lzma
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

import bpy

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src" / "scripts"
OLD_PREFERENCES = REPO / "tests" / "plugin_import" / "userpref_blender_3_0.blend.xz"
PACKAGE = "mixar.modules.plugin_import"

ADDON = '''bl_info = {{"name": "{name}", "blender": ({major}, {minor}, 0), "category": "Object"}}
MADE_FOR = "{major}.{minor}"
{extra}
def register(): pass
def unregister(): pass
'''
MANIFEST = '''schema_version = "1.0.0"
id = "{name}"
version = "1.0.0"
name = "{name}"
tagline = "Smoke test"
maintainer = "Mixar"
type = "add-on"
blender_version_min = "4.2.0"
license = ["SPDX:GPL-3.0-or-later"]
'''


def _addon(base, version, name, extra="", package=True):
    root = base / version / "scripts" / "addons"
    major, minor = version.split(".")
    text = ADDON.format(name=name, major=major, minor=minor, extra=extra)
    path = root / name / "__init__.py" if package else root / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _extension(base, version, repo, name):
    pkg = base / version / "extensions" / repo / name
    pkg.mkdir(parents=True)
    (pkg / "blender_manifest.toml").write_text(MANIFEST.format(name=name), encoding="utf-8")
    (pkg / "__init__.py").write_text("def register(): pass\ndef unregister(): pass\n",
                                     encoding="utf-8")


def _fake_machine(home):
    """Point every platform's Blender config root at ``home`` and fill it."""
    os.environ.update(HOME=str(home), USERPROFILE=str(home),
                      APPDATA=str(home / "AppData" / "Roaming"),
                      XDG_CONFIG_HOME=str(home / ".config"))
    from mixar.modules.plugin_import.core.discovery import blender_base_dirs

    [base] = blender_base_dirs()
    _extension(base, "5.3", "user_default", "smoke_new_ext")
    (base / "5.1" / "config").mkdir(parents=True)
    _extension(base, "4.2", "blender_org", "smoke_mid_ext")
    _addon(base, "3.6", "smoke_both")
    _addon(base, "3.6", "smoke_only_36", package=False)
    _addon(base, "3.4", "smoke_both")
    _addon(base, "3.4", "smoke_only_34")
    _addon(base, "3.4", "smoke_removed_api", extra="import bgl")
    config = base / "3.6" / "config"
    config.mkdir()
    (config / "userpref.blend").write_bytes(lzma.decompress(OLD_PREFERENCES.read_bytes()))


def _register():
    """(Re-)register the src/ copies of the import state and operators."""
    from importlib import import_module

    for name in [n for n in sys.modules if n.startswith(PACKAGE)]:
        del sys.modules[name]
    props = import_module(f"{PACKAGE}.ui.properties.plugin_import_props")
    ops = import_module(f"{PACKAGE}.ui.operators.plugin_import_ops")
    first_launch = import_module(f"{PACKAGE}.ui.operators.quick_setup_import_op")
    props.register()
    for cls in ops.classes + first_launch.classes:
        bpy.utils.register_class(cls)


def _require_throwaway_profile():
    """Stop unless this app really writes to the folder the caller set aside."""
    config = Path(bpy.utils.user_resource("CONFIG")).resolve()
    chosen = os.environ.get("MIXAR_USER_RESOURCES")
    if not chosen or not config.is_relative_to(Path(chosen).resolve()):
        raise SystemExit(f"Refusing to run: this app would save to {config}. Set "
                         "MIXAR_USER_RESOURCES first.")


def _run_import(button):
    """Press ``button`` and pump its timer (a background app runs none)."""
    from mixar.modules.plugin_import.core import settings_job

    started = time.perf_counter()
    outcome = button()
    longest = pressed = time.perf_counter() - started
    while settings_job.is_running():
        step = time.perf_counter()
        settings_job.tick()
        longest = max(longest, time.perf_counter() - step)
        time.sleep(0.02)
    return outcome == {"FINISHED"}, {"press_ms": round(pressed * 1000), "longest_step_ms": round(
        longest * 1000), "total_s": round(time.perf_counter() - started, 1)}


def _shortcuts(keymap):
    keymaps = bpy.context.window_manager.keyconfigs.user.keymaps
    return {(item.idname, item.type): item for item in keymaps[keymap].keymap_items}


def _mixar_colors(theme):
    """Mixar's own theme values; empty on stock Blender."""
    ui = theme.user_interface
    out = {name: tuple(getattr(ui, name)) for name in ui.bl_rna.properties.keys()
           if name.startswith("mixar_") and hasattr(getattr(ui, name), "__len__")}
    if hasattr(theme, "mixie"):
        out["moodboard"] = tuple(theme.mixie.space.back)
    return out


def _check_addons(state, checks, detail):
    rows = {p.name: p.source_version for p in state.plugins}
    checks["every_version_listed"] = rows == {
        "smoke_new_ext": "5.3", "smoke_mid_ext": "4.2", "smoke_both": "3.6",
        "smoke_only_36": "3.6", "smoke_only_34": "3.4", "smoke_removed_api": "3.4"}
    status = {p.name: p.status for p in state.plugins}
    detail["addon_status"] = status
    checks["one_bad_addon_does_not_stop_the_rest"] = status == {
        name: "enable_failed" if name == "smoke_removed_api" else "enabled" for name in rows}
    enabled = set(bpy.context.preferences.addons.keys())
    checks["really_enabled"] = {
        "bl_ext.user_default.smoke_new_ext", "bl_ext.user_default.smoke_mid_ext",
        "smoke_both", "smoke_only_36", "smoke_only_34"} <= enabled
    checks["newest_copy_wins"] = getattr(
        sys.modules.get("smoke_both"), "MADE_FOR", None) == "3.6"


def _check_keymaps(checks):
    objects = _shortcuts("Object Mode")
    checks["shortcut_changed"] = (("object.select_all", "F13") in objects
                                  and objects["object.select_all", "F13"].properties.action
                                  == "SELECT")
    cube = objects.get(("mesh.primitive_cube_add", "F15"))
    checks["shortcut_added_with_settings"] = bool(
        cube and cube.shift and cube.properties.size == 3.5
        and tuple(cube.properties.location) == (1.0, 2.0, 3.0))
    checks["addon_shortcut_kept"] = ("my_old_addon.do_it", "F16") in objects
    checks["shortcut_deleted"] = not any(
        item.type == "H" and not item.properties.unselected
        for (idname, _key), item in objects.items() if idname == "object.hide_view_set")
    keymaps = bpy.context.window_manager.keyconfigs.user.keymaps
    checks["only_that_shortcut_disabled"] = {
        bool(item.ctrl): item.active for item in keymaps["3D View"].keymap_items
        if (item.idname, item.type) == ("view3d.view_selected", "NUMPAD_PERIOD")
    } == {True: False, False: True}
    options = bpy.context.window_manager.keyconfigs.active.preferences
    checks["select_button_and_spacebar"] = (
        options.select_mouse, options.spacebar_action) == ("RIGHT", "SEARCH")


def _close(value, wanted):
    return all(abs(a - b) < 0.005 for a, b in zip(value, wanted))


def _check_theme(checks, mixar_before):
    theme = bpy.context.preferences.themes[0]
    checks["theme_colors"] = (
        _close(theme.user_interface.wcol_regular.inner, (0.8, 0.7, 0.6, 1.0))
        and _close(theme.user_interface.wcol_regular.text, (0.0, 0.0, 0.0))
        and _close(theme.view_3d.space.gradients.high_gradient, (0.95, 0.9, 0.7))
        and _close(theme.view_3d.object_active, (1.0, 0.0, 1.0))
        and _close(theme.bone_color_sets[0].normal, (0.1, 0.2, 0.3))
        and theme.node_editor.noodle_curving == 7)
    checks["mixar_colors_untouched"] = _mixar_colors(theme) == mixar_before


def main():
    _require_throwaway_profile()
    sys.path.insert(0, str(SRC))
    _register()
    bpy.utils.keyconfig_init()    # background Blender leaves the keymaps empty
    bpy.context.window_manager.keyconfigs.update()
    checks, detail = {}, {}
    mixar_before = _mixar_colors(bpy.context.preferences.themes[0])
    with tempfile.TemporaryDirectory() as tmp:
        _fake_machine(Path(tmp))
        state = bpy.context.window_manager.mixie_plugin_import
        checks["theme_is_opt_in"] = (state.import_addons, state.import_keymaps,
                                     state.import_theme) == (True, True, False)
        state.import_theme = True
        checks["scan_finished"] = bpy.ops.mixie.scan_blender_plugins() == {"FINISHED"}
        checks["import_finished"], detail["timing"] = _run_import(
            bpy.ops.mixie.import_blender_settings)
        detail["summary"] = state.last_summary.split("\n")
        _check_addons(state, checks, detail)
        _check_keymaps(checks)
        _check_theme(checks, mixar_before)

        # What was saved is what the next launch reads.
        bpy.ops.wm.read_userpref()
        bpy.utils.keyconfig_init()
        bpy.context.window_manager.keyconfigs.update()
        saved = {}
        _check_keymaps(saved)
        _check_theme(saved, mixar_before)
        checks["survives_restart"] = all(saved.values())
        detail["after_restart"] = [name for name, ok in saved.items() if not ok]

        # The first-launch splash's offer and button.
        from mixar.modules.plugin_import.core import first_run

        found = first_run.offer()
        checks["first_launch_offer"] = found is not None and (
            found.versions, found.addons, found.preferences) == (
                ("5.3", "4.2", "3.6", "3.4"), 6, ("3.6",))
        checks["first_launch_button"], _timing = _run_import(bpy.ops.mixie.quick_setup_import)
        detail["second_summary"] = state.last_summary.split("\n")
        checks["second_import_changes_nothing"] = (
            "Add-ons: 0 imported" in state.last_summary
            and "Keymaps: 0 changes" in state.last_summary)
    return checks, detail


if __name__ == "__main__":
    try:
        checks, detail = main()
    except Exception:  # noqa: BLE001 - the result line must always be printed
        checks, detail = {"ran": False}, {"error": traceback.format_exc()}
    ok = all(checks.values())
    print("__RESULT__" + json.dumps({"ok": ok, "checks": checks, "detail": detail}))
    if not ok:
        raise SystemExit(1)
