# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Start crash reporting (``modules/common/crash_reports``).

- installs ``sys.excepthook`` / ``threading.excepthook`` reporters;
- starts the reporter's worker thread;
- a ``bpy.app.timers`` heartbeat (first after ``FIRST_TICK_S``, then every
  ``TICK_S``) takes a context snapshot on the main thread and hands it to the
  worker, which refreshes this session's breadcrumb, sends crash files left by
  earlier sessions and sends queued exceptions once the user is signed in with
  Share Usage Data on. It also reports freezes (``crash_reports/core/freezes.py``);
- Python's ``faulthandler`` writes the Python stacks of a native crash to
  ``<state>/pyfault-<pid>.txt`` (``crash_reports/core/pyfault.py``); the next
  launch pairs it with the crash log. Blender's own crash handler was
  installed by ``main_signal_setup()`` in ``main()`` before Python started, so
  faulthandler runs first and chains to it;
- a clean quit removes this session's breadcrumb and faulthandler file.

Headless runs (``--background``: sandbox children, CI, render workers) report
nothing.
"""

import atexit
import os
import tempfile

import bpy

_reporter = None
_state_path = None
_atexit_registered = False


def _temp_dirs() -> list[str]:
    """Where Blender's handler writes crash logs (BKE_tempdir_base)."""
    dirs = []
    session = getattr(bpy.app, "tempdir", "") or ""
    if session:
        dirs.append(os.path.dirname(os.path.normpath(session)))
    dirs.append(tempfile.gettempdir())
    unique = []
    for directory in dirs:
        if directory and directory not in unique:
            unique.append(directory)
    return unique


def _state_dir() -> str:
    from mixar.modules.common.crash_reports.constants import STATE_SUBDIR

    base = bpy.utils.user_resource("CONFIG", path="mixar", create=True)
    return os.path.join(base, STATE_SUBDIR)


def _stall_log() -> str | None:
    """The native freeze log this process writes to; None when it is switched off."""
    if os.environ.get("MIXAR_STALL_LOG", "") in ("off", "0"):
        return None
    from mixar.modules.common.utils.stall_log import stall_log_path

    return stall_log_path()


def last_context() -> dict:
    """The latest machine and document snapshot (any thread)."""
    return {**_reporter.static, **_reporter.current()} if _reporter is not None else {}


def freeze_totals() -> dict:
    """How often and how long this session froze, read up to now. No ``bpy``: also runs at quit."""
    monitor = _reporter.freezes if _reporter is not None else None
    if monitor is None:
        return {}
    monitor.poll(last_context())
    return monitor.totals()


def _heartbeat():
    from mixar.modules.common.crash_reports.constants import TICK_S
    from mixar.modules.common.crash_reports.core import context as crash_context

    reporter = _reporter
    if reporter is None:
        return None
    try:
        reporter.heartbeat(crash_context.snapshot(bpy.context))
    except Exception:  # noqa: BLE001 - a snapshot failure skips one beat
        pass
    return TICK_S


def _on_exit():
    """A clean quit: stop faulthandler and the worker, drop this session's
    breadcrumb and faulthandler file."""
    try:
        from mixar.modules.common.crash_reports.core import pyfault

        pyfault.disable(remove=True)
    except Exception:  # noqa: BLE001
        pass
    reporter = _reporter
    if reporter is not None:
        reporter.stop(clean=True)
    elif _state_path:
        from mixar.modules.common.crash_reports.core.store import Store

        Store(_state_path).remove_session(os.getpid())


def _enable_faulthandler(state_path: str) -> None:
    try:
        from mixar.modules.common.crash_reports.core import pyfault

        pyfault.enable(state_path)
    except Exception:  # noqa: BLE001 - no Python stack is better than no start-up
        pass


def register() -> None:
    global _reporter, _state_path, _atexit_registered
    if bpy.app.background or _reporter is not None:
        return
    try:
        from mixar.modules.common.crash_reports.constants import FIRST_TICK_S
        from mixar.modules.common.crash_reports.core import context as crash_context
        from mixar.modules.common.crash_reports.core import excepthook
        from mixar.modules.common.crash_reports.core.harvest import default_report_dirs
        from mixar.modules.common.crash_reports.core.reporter import Reporter

        static = crash_context.static_context()
        _state_path = _state_dir()
        _enable_faulthandler(_state_path)
        _reporter = Reporter(state_dir=_state_path, temp_dirs=_temp_dirs(), static=static,
                             report_dirs=default_report_dirs(static.get("platform", "")),
                             stall_log_path=_stall_log())
        _reporter.start()
        excepthook.install(_reporter, static)
        if not bpy.app.timers.is_registered(_heartbeat):
            bpy.app.timers.register(_heartbeat, first_interval=FIRST_TICK_S, persistent=True)
        if not _atexit_registered:
            atexit.register(_on_exit)
            _atexit_registered = True
    except Exception:  # noqa: BLE001 - crash reporting never blocks start-up
        _reporter = None


def unregister() -> None:
    global _reporter
    try:
        from mixar.modules.common.crash_reports.core import excepthook

        excepthook.uninstall()
    except Exception:  # noqa: BLE001
        pass
    if bpy.app.timers.is_registered(_heartbeat):
        bpy.app.timers.unregister(_heartbeat)
    if _reporter is not None:
        # An add-on reload is not a quit: keep the breadcrumb, a later
        # register() rewrites it.
        _reporter.stop(clean=False)
    _reporter = None
