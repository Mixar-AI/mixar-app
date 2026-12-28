# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Agent-facing import of previous Blender settings (backend tool scripts).

A tool script calls one of these and prints the JSON-safe dict it returns::

    from mixar.modules.plugin_import.core.agent_api import start_import
    print("__RESULT__" + json.dumps(start_import({"keymaps": True})))

This is the ONLY part of the module the agent sandbox may import: it takes
yes/no choices and a version number, never a path, so a script cannot use it
to install code of its own. No function raises, every string is English, and
no local path appears. Contract: ``docs/modules/onboarding-plugin-import.md``.
"""

from __future__ import annotations

from typing import Any

PARTS = ("addons", "keymaps", "theme")


def list_sources() -> dict[str, Any]:
    """What could be imported: ``{"addons": {version: count}, "preferences":
    [version, ...]}``, newest first. Keymaps and theme come from a version in
    ``preferences``."""
    from .discovery import find_preference_versions
    from .source_select import scan_sources

    try:
        scan = scan_sources()
        counts: dict[str, int] = {}
        for info in scan.plugins if scan else ():
            counts[info.source_version] = counts.get(info.source_version, 0) + 1
        return {"addons": counts, "preferences": [v for v, _path in find_preference_versions()]}
    except Exception as exc:  # noqa: BLE001 - the agent always gets a dict
        return {"error": f"Could not look for Blender versions ({type(exc).__name__})"}


def start_import(params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Start importing. params: ``addons`` / ``keymaps`` / ``theme`` (bool,
    default False) and ``version`` (str, optional: where keymaps and theme come
    from, default the newest Blender with saved preferences).

    Returns ``{"import_id", "status": "started"}``, or ``{"import_id": None,
    "status": "failed", "error"}``. Follow it with :func:`import_status`.
    """
    from . import report, settings_job
    from .discovery import find_preference_versions

    params = params if isinstance(params, dict) else {}
    try:
        choice = {name: params.get(name) is True for name in PARTS}
        version = str(params.get("version") or "")
        if version and version not in dict(find_preference_versions()):
            return _refused(f"Blender {version[:8]} has no saved preferences on this computer")
        job = settings_job.SettingsImport(version=version, **choice)
        error = settings_job.start(job, report.publish)
    except Exception as exc:  # noqa: BLE001 - the agent always gets a dict
        return _refused(f"The import could not start ({type(exc).__name__})")
    if error:
        return _refused(error)
    report.mark_running()
    return {"import_id": job.id, "status": "started"}


def _refused(error: str) -> dict[str, Any]:
    return {"import_id": None, "status": "failed", "error": error}


def import_status(import_id: str) -> dict[str, Any]:
    """``{"status": "running" | "done", <part>: {...}}``; an unknown id is
    ``failed``. A part that did not work carries ``error``; ``addons`` lists
    each add-on that did not work under ``problems``."""
    from ..constants import ENABLE_FAILED
    from . import settings_job

    job = settings_job.lookup(str(import_id or ""))
    if job is None:
        return {"status": "failed", "error": "Unknown import_id"}
    if not job.done:
        return {"status": "running"}
    parts = {name: {key: value for key, value in data.items() if key != "status"}
             for name, data in job.result.items()}
    # Exceptions from the filesystem and third-party add-ons may contain
    # local paths. Keep the full text in the local report only.
    if "problems" in parts.get("addons", {}):
        status = job.result["addons"]["status"]
        problems = []
        for item in parts["addons"]["problems"]:
            name = item["name"]
            reason = ("Could not enable add-on" if status[name] == ENABLE_FAILED
                      else "Could not copy add-on")
            problems.append({"name": name, "reason": reason})
        parts["addons"]["problems"] = problems
    return {"status": "done", **parts}
