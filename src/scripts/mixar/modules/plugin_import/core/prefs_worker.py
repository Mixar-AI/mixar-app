# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read keymaps and theme out of an old Blender's ``userpref.blend``.

The file is Blender's binary format and changes with every release, so a
background Mixar loads a copy of it (``prefs_worker_script.py``) and answers
in JSON. Call :func:`read_preferences` from a worker thread; it never touches
``bpy``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from mixar.config.logging_config import get_logger

from ..constants import KEYCONFIG_PRESETS_SUBDIR, MIXAR_PREFERENCES_FILE, PREFERENCES_FILE
from .old_preferences import parse_old_preferences
from .theme_data import drop_missing

logger = get_logger(__name__)

SCRIPT = Path(__file__).with_name("prefs_worker_script.py")
TIMEOUT_S = 180
_PROFILE_ENV = ("MIXAR_USER_", "BLENDER_USER_")


class PreferencesUnreadable(RuntimeError):
    """The old preferences could not be read at all."""


def worker_command(binary: str) -> list[str]:
    """How to start the background app, without the plan argument.

    Not ``--factory-startup``: the app must load the old preferences by itself
    as it starts. ``wm.read_userpref`` would do it later, but it also applies
    the 3D mouse settings and crashes an app that has no input devices.
    """
    return [binary, "-b", "--disable-autoexec", "--log", "blend", "--log-level", "info",
            "--python", str(SCRIPT), "--"]


def _environment(profile: Path) -> dict[str, str]:
    """This process's environment with every user folder moved to ``profile``."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(_PROFILE_ENV)}
    env.update({f"{prefix}RESOURCES": str(profile) for prefix in _PROFILE_ENV})
    return env


def read_preferences(
    version_dir: Path, *, keymaps: bool, theme: bool, command: list[str]
) -> dict:
    """``{"keymaps": ..., "theme": ...}`` for one Blender version.

    A part that failed is ``{"error": ...}`` or absent. The original files are
    only ever read. A theme from before 5.0 takes a second start, with a copy
    Blender does not reset (``old_preferences``).
    """
    original = (version_dir / PREFERENCES_FILE).read_bytes()
    old, result = None, {}
    if theme:
        try:
            old = parse_old_preferences(original)
        except ValueError as exc:
            theme, result["theme"] = False, {"error": str(exc)}
    if keymaps or (theme and old is None):
        result.update(_ask(original, version_dir, command,
                           keymaps=keymaps, theme=theme and old is None))
    if theme and old is not None:
        result.update(_ask(old.as_compatible(), version_dir, command, keymaps=False, theme=True))
        if "values" in result.get("theme", {}):
            result["theme"].update(
                values=drop_missing(result["theme"]["values"], old.theme_field_names()),
                partial=True)
    if not result:
        raise PreferencesUnreadable("no answer")
    return result


def _loaded_preferences(log_path: Path, target: Path) -> bool:
    """Check the native loader's success record for this exact temporary copy.

    wm_homefile_read_ex in wm_files.cc emits this only after a successful
    BKE_blendfile_userdef_read. A worker with factory defaults can still
    return valid JSON and exit normally, even from the right CONFIG folder.
    """
    expected = f'| Read prefs: "{target.as_posix()}"'.encode("utf-8")
    with log_path.open("rb") as log:
        return any(expected in line.replace(b"\\", b"/") for line in log)


def _ask(userpref: bytes, version_dir: Path, command: list[str], **parts: bool) -> dict:
    """What a background app that starts with ``userpref`` says; {} if nothing."""
    with tempfile.TemporaryDirectory(prefix="mixar_prefs_", ignore_cleanup_errors=True) as tmp:
        profile = Path(tmp) / "profile"
        target = profile / MIXAR_PREFERENCES_FILE
        target.parent.mkdir(parents=True)
        target.write_bytes(userpref)
        presets = version_dir / KEYCONFIG_PRESETS_SUBDIR
        if parts["keymaps"] and presets.is_dir():
            # A custom base keymap must exist for the changes to be read against it.
            shutil.copytree(presets, profile / KEYCONFIG_PRESETS_SUBDIR,
                            ignore=shutil.ignore_patterns("__pycache__"))
        result = Path(tmp) / "result.json"
        plan = Path(tmp) / "plan.json"
        plan.write_text(json.dumps({"userpref": str(target), "result": str(result), **parts}),
                        encoding="utf-8")
        log_path = Path(tmp) / "worker.log"
        with log_path.open("wb") as log:
            try:
                code = subprocess.run(    # noqa: S603 - our own binary and script
                    [*command, str(plan)], stdout=log, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL, env=_environment(profile), timeout=TIMEOUT_S,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    if sys.platform == "win32" else 0,
                ).returncode
            except subprocess.TimeoutExpired:
                code = "timeout"
        if not _loaded_preferences(log_path, target):
            logger.error("Background reader did not load the preferences copy (%s)", code)
            return {}
        try:
            return json.loads(result.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            logger.error("Reading old preferences failed (%s): %s", code, tail)
            return {}
