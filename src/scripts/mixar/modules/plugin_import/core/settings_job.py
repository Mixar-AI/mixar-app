# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""One "Import Previous Blender Settings" run: add-ons, keymaps, theme.

A run has two halves. A worker thread does everything slow: scanning, copying
add-ons, and reading the old preferences in a background Mixar. A timer then
applies the result on the main thread in small steps (one add-on at a time).
Add-ons come first, so a shortcut for an add-on finds its operator.

Sources are always found again here, from Blender's own folders. A caller
names plugins and a version, never a path: enabling an add-on runs its code,
and this must not become a way to run a file from anywhere else.
"""

from __future__ import annotations

import itertools
import threading
from dataclasses import dataclass, field
from pathlib import Path

import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_

from ..constants import ENABLE_FAILED, STATUS_FAILED
from . import importer, settings_apply
from .discovery import find_preference_versions
from .prefs_worker import PreferencesUnreadable, read_preferences, worker_command
from .source_select import scan_sources

logger = get_logger(__name__)

_POLL_S = 0.1
_STEP_S = 0.01
_KEEP = 8    # finished runs an agent may still ask about

BUSY = n_("Another import is still running")
NOTHING_CHOSEN = n_("Choose what to import first")
NO_BLENDER = n_("No Blender installation found to import from")
NO_PLUGINS = n_("No add-ons found in any Blender version")
NO_PREFERENCES = n_("No saved Blender preferences found")
UNREADABLE = n_("The old preferences could not be read")
GONE = n_("No longer in the Blender folder")


@dataclass
class SettingsImport:
    """What to import, and what came of it (``result`` is JSON-safe)."""

    addons: bool = False
    keymaps: bool = False
    theme: bool = False
    version: str = ""                             # "" = newest with preferences
    selection: dict[str, bool] | None = None      # None = every plugin, enabled
    id: str = ""
    done: bool = False
    result: dict = field(default_factory=dict)

    # Set on the main thread before the worker starts.
    targets: importer.Targets | None = None
    command: list[str] = field(default_factory=list)
    # Handed from the worker to the main thread.
    copied: tuple | None = None
    preferences: dict = field(default_factory=dict)
    version_dir: Path | None = None

    # -- worker thread ------------------------------------------------------

    def prepare(self) -> None:
        for wanted, step in ((self.addons, self._copy_addons),
                             (self.keymaps or self.theme, self._read_preferences)):
            if not wanted:
                continue
            try:
                step()
            except Exception:  # noqa: BLE001 - one half must not lose the other
                logger.exception("Settings import step failed")
                self._fail_missing(step == self._copy_addons)

    def _fail_missing(self, addons: bool) -> None:
        names = ("addons",) if addons else self._preference_parts()
        for name in names:
            self.result.setdefault(name, {"error": UNREADABLE})

    def _preference_parts(self) -> list[str]:
        return [name for name in ("keymaps", "theme") if getattr(self, name)]

    def _copy_addons(self) -> None:
        scan = scan_sources()
        if scan is None or not scan.has_plugins:
            self.result["addons"] = {"error": NO_BLENDER if scan is None else NO_PLUGINS}
            return
        selection = self.selection
        if selection is None:
            selection = {info.name: True for info in scan.plugins}
        plugins = [info for info in scan.plugins if info.name in selection]
        summary, enable_ids = importer.copy_all(plugins, self.targets)
        found = {info.name for info in plugins}
        for name in (name for name in selection if name not in found):
            summary.failed += 1
            summary.items.append(importer.ItemOutcome(name, "", STATUS_FAILED, message=GONE))
        self.result["addons"] = {"versions": scan.plugin_versions}
        self.copied = (summary, enable_ids, selection)

    def _read_preferences(self) -> None:
        versions = dict(find_preference_versions())
        version = self.version or next(iter(versions), "")
        self.version_dir = versions.get(version)
        parts = self._preference_parts()
        if self.version_dir is None:
            self.result.update({name: {"error": NO_PREFERENCES} for name in parts})
            return
        try:
            data = read_preferences(self.version_dir, keymaps=self.keymaps, theme=self.theme,
                                    command=self.command)
        except PreferencesUnreadable:
            data = {}
        for name in parts:
            part = data.get(name) or {"error": "missing"}
            self.result[name] = {"version": version}
            if "error" in part:
                logger.error("Old %s unreadable: %s", name, part["error"])
                self.result[name]["error"] = UNREADABLE
            else:
                self.preferences[name] = part

    # -- main thread --------------------------------------------------------

    def apply_steps(self):
        """Apply what the worker prepared, a short step at a time."""
        if self.copied is not None:
            summary, enable_ids, selection = self.copied
            yield from importer.enable_steps(summary, enable_ids, selection)
            self.result["addons"].update(_addons_result(summary))
        for name, apply in (("keymaps", lambda data: settings_apply.apply_keymaps(
                                data, self.version_dir)),
                            ("theme", settings_apply.apply_theme)):
            if name not in self.preferences:
                continue
            yield
            try:
                self.result[name].update(apply(self.preferences[name]))
            except Exception:  # noqa: BLE001 - the other parts still count
                logger.exception("Applying imported %s failed", name)
                self.result[name]["error"] = UNREADABLE
        yield
        if any("error" not in part for part in self.result.values()):
            importer.save_userpref()


def _addons_result(summary: importer.ImportSummary) -> dict:
    return {
        "imported": summary.imported, "already_present": summary.already_present,
        "enabled": summary.enabled, "failed": summary.failed,
        "enable_failed": summary.enable_failed,
        "status": {o.name: o.enable_status or o.import_status for o in summary.items},
        "problems": [{"name": o.name, "reason": o.message} for o in summary.items
                     if o.import_status == STATUS_FAILED or o.enable_status == ENABLE_FAILED],
    }


# ---------------------------------------------------------------------------
# Running one
# ---------------------------------------------------------------------------

_ids = itertools.count(1)
_runs: dict[str, SettingsImport] = {}
_active: tuple[SettingsImport, threading.Thread] | None = None
_steps = None
_on_done = None


def is_running() -> bool:
    return _active is not None


def lookup(import_id: str) -> SettingsImport | None:
    return _runs.get(import_id)


def start(job: SettingsImport, on_done) -> str:
    """Start ``job``; returns "" or why it cannot start. Main thread only.

    ``on_done(job)`` runs on the main thread when everything is applied.
    """
    global _active, _on_done
    if is_running():
        return BUSY
    if not (job.addons or job.keymaps or job.theme):
        return NOTHING_CHOSEN
    job.id = f"settings-{next(_ids)}"
    job.command = worker_command(bpy.app.binary_path)
    if job.addons:
        job.targets = importer.resolve_targets()
    _runs[job.id] = job
    for old in list(_runs)[:-_KEEP]:
        del _runs[old]
    thread = threading.Thread(target=job.prepare, name="mixar-settings-import", daemon=True)
    _active, _on_done = (job, thread), on_done
    thread.start()
    bpy.app.timers.register(tick, first_interval=_POLL_S, persistent=True)
    return ""


def tick():
    """One timer pass: wait for the worker, then apply step by step."""
    global _active, _steps
    if _active is None:
        return None
    job, thread = _active
    if thread.is_alive():
        return _POLL_S
    if _steps is None:
        _steps = job.apply_steps()
    try:
        next(_steps)
        return _STEP_S
    except StopIteration:
        pass
    except Exception:  # noqa: BLE001 - the run must end, or none can start again
        logger.exception("Settings import failed")
    _active, _steps = None, None
    job.done = True
    job.copied, job.preferences = None, {}
    _on_done(job)
    return None
