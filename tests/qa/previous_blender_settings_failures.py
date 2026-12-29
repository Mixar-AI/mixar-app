# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise failed Blender imports in disposable homes and real Mixar processes.

Run with Python outside the app, passing the built Mixar executable::

    python3 tests/qa/previous_blender_settings_failures.py /path/to/Mixar
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def _in_app(case, root):
    import bpy

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import previous_blender_settings_blender_smoke as smoke

    if (Path(bpy.utils.user_resource("CONFIG")).resolve() != root / "profile/config"
            or not (root / "qa-only").is_file()):
        raise RuntimeError("Expected an isolated test profile")
    sys.path.insert(0, str(smoke.SRC))
    smoke._register()
    bpy.utils.keyconfig_init()
    bpy.context.window_manager.keyconfigs.update()
    smoke._fake_machine(root / "home")

    from mixar.modules.plugin_import.core import agent_api, discovery, settings_job

    [base] = discovery.blender_base_dirs()
    if case == "corrupt":
        config = base / "5.3/config"
        config.mkdir()
        (config / "userpref.blend").write_bytes(b"")
        theme = base / "5.3/extensions/blender_org/qa_theme_only"
        theme.mkdir(parents=True)
        manifest = smoke.MANIFEST.format(name=theme.name).replace('type = "add-on"', 'type = "theme"')
        (theme / "blender_manifest.toml").write_text(manifest, encoding="utf-8")
        (theme / "default.xml").write_text("<bpy><Theme/></bpy>", encoding="utf-8")
        before = bpy.context.preferences.themes[0].view_3d
        before.object_active = (0.125, 0.375, 0.625)
        color = tuple(before.object_active)
        # Exercise the default add-on path with Theme off, then request the broken file.
        state = bpy.context.window_manager.mixie_plugin_import
        state.import_keymaps = state.import_theme = False
        smoke._run_import(bpy.ops.mixie.import_blender_settings)
        copied = root / "profile/extensions/user_default/qa_theme_only"
        checks = {
            "theme_excluded": agent_api.list_sources()["addons"].get("5.3") == 1,
            "theme_not_copied": not copied.exists(),
        }
    else:
        checks = {}

    started = agent_api.start_import({"addons": case == "blocked", "keymaps": True, "theme": True})
    if not started["import_id"]:
        raise RuntimeError(started["error"])
    while settings_job.is_running():
        settings_job.tick()
        time.sleep(0.02)
    result = agent_api.import_status(started["import_id"])
    if case == "corrupt":
        checks["reported_unreadable"] = all(
            result[part].get("error") == settings_job.UNREADABLE for part in ("keymaps", "theme"))
        checks["kept_existing_color"] = tuple(before.object_active) == color
    else:
        checks["blocked_extensions_reported"] = result["addons"]["failed"] == 2
        checks["legacy_addons_enabled"] = result["addons"]["enabled"] == 3
        checks["keymaps_applied"] = result["keymaps"]["applied"] > 0
        checks["theme_applied"] = smoke._close(
            bpy.context.preferences.themes[0].view_3d.object_active, (1.0, 0.0, 1.0))
        checks["no_paths_in_agent_errors"] = str(root) not in str(result["addons"]["problems"])
        checks["blocker_untouched"] = (root / "profile/extensions/user_default").is_file()
    print("__RESULT__" + json.dumps(checks), flush=True)


def _run(binary, case):
    with tempfile.TemporaryDirectory(prefix="mixar_import_") as tmp:
        root = Path(tmp).resolve()
        (root / "qa-only").touch()
        (root / "home").mkdir()
        (root / "profile/config").mkdir(parents=True)
        if case == "blocked":
            (root / "profile/extensions").mkdir()
            (root / "profile/extensions/user_default").touch()
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("MIXAR_USER_", "BLENDER_USER_"))}
        env.update(HOME=str(root / "home"), USERPROFILE=str(root / "home"), MIXAR_QA="1",
                   MIXAR_USER_RESOURCES=str(root / "profile"),
                   BLENDER_USER_RESOURCES=str(root / "profile"))
        proc = subprocess.run(
            [binary, "-b", "--factory-startup", "--python-exit-code", "1",
             "--python", str(Path(__file__).resolve()), "--", case, str(root)],
            env=env, capture_output=True, text=True, errors="replace", timeout=480)
        if proc.returncode:
            print((proc.stdout + proc.stderr)[-2500:], file=sys.stderr)
            return False
        line = next(s for s in proc.stdout.splitlines() if s.startswith("__RESULT__"))
        checks = json.loads(line.removeprefix("__RESULT__"))
        print(case, checks, flush=True)
        return all(checks.values())


if __name__ == "__main__":
    if "--" in sys.argv:
        _in_app(sys.argv[-2], Path(sys.argv[-1]).resolve())
    else:
        passed = [_run(sys.argv[1], case) for case in ("corrupt", "blocked")]
        raise SystemExit(0 if all(passed) else 1)
