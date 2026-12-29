# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mixar started by opening a project still offers the crashed session.

The startup file is read after the add-on registered, and a file read drops
every timer that is not persistent: the restore dialog and the crash report
never ran on such a launch (and there is no splash to offer it either).
"""

import os
import time
from types import SimpleNamespace

import pytest

from mixar.modules.session_recovery import journal


class _Timers:
    """``bpy.app.timers`` as far as a file load is concerned."""

    def __init__(self):
        self.entries = {}

    def register(self, fn, *, first_interval=0.0, persistent=False):
        self.entries[fn] = persistent

    def is_registered(self, fn):
        return fn in self.entries

    def unregister(self, fn):
        del self.entries[fn]

    def open_file(self):
        self.entries = {fn: keep for fn, keep in self.entries.items() if keep}

    def fire(self):
        for fn in list(self.entries):
            if fn() is None:
                self.entries.pop(fn, None)


@pytest.fixture
def launch(tmp_path, monkeypatch):
    """Register the module over a session that crashed a minute ago."""
    from mixar.bootstrap import splash_menu
    from mixar.modules.session_recovery import runtime

    root = str(tmp_path / "recovery")
    now = time.time()
    crashed = journal.Journal(root, pid=4242, now=now - 3600)
    autosave = tmp_path / "4242_autosave.mixar"
    autosave.write_bytes(b"work")
    crashed.add_save_point(str(autosave), now=now - 60, reason="timer", cost_s=0.1,
                           original_path="")
    os.close(crashed._lock_fd)  # the process is gone, its lock with it
    crashed._lock_fd = None

    run = SimpleNamespace(runtime=runtime, timers=_Timers(), prompts=[], reports=[])
    for key, value in {"journal": None, "offer": None, "scheduler": None,
                       "decided": False, "prompted": False}.items():
        monkeypatch.setitem(runtime._state, key, value)
    monkeypatch.setattr(runtime.bpy.app, "timers", run.timers)
    monkeypatch.setattr(runtime.bpy.app, "version_string", "5.3.0", raising=False)
    for name in ("depsgraph_update_post", "save_post", "load_post"):
        monkeypatch.setattr(runtime.bpy.app.handlers, name, [])
    monkeypatch.setattr(runtime.bpy.data, "filepath", "", raising=False)
    monkeypatch.setattr(runtime, "enabled", lambda: True)
    monkeypatch.setattr(runtime, "recovery_root", lambda: root)
    monkeypatch.setattr(runtime, "_main_window", lambda: SimpleNamespace())
    monkeypatch.setattr(runtime, "_tick", lambda: 1.0)
    monkeypatch.setattr(runtime.atexit, "register", lambda fn: None)
    monkeypatch.setattr(runtime.telemetry, "app_session_id", lambda: "this-launch")
    monkeypatch.setattr(runtime.telemetry, "report_startup",
                        lambda *offers: run.reports.append(offers))
    monkeypatch.setattr(splash_menu, "onboarding_can_start", lambda: True)
    monkeypatch.setattr(runtime.bpy.ops.mixar, "crashed_session_prompt",
                        lambda *args: run.prompts.append(args), raising=False)
    runtime.register()
    assert runtime.current_offer() is not None
    yield run
    if runtime._state["journal"] is not None:
        runtime._state["journal"].close_clean()


def _open_project(run):
    run.timers.open_file()
    for handler in list(run.runtime.bpy.app.handlers.load_post):
        handler("")


@pytest.mark.parametrize("with_project", [False, True], ids=["plain", "opened with a project"])
def test_the_crashed_session_is_offered_once(launch, with_project):
    if with_project:
        _open_project(launch)
    for _ in range(3):
        launch.timers.fire()

    assert len(launch.prompts) == 1
    assert len(launch.reports) == 1


def test_unregister_takes_the_pending_dialog_with_it(launch):
    _open_project(launch)
    launch.runtime.unregister()
    launch.timers.fire()

    assert launch.prompts == []
    assert not launch.timers.is_registered(launch.runtime._prompt_tick)
