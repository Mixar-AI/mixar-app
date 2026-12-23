# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Windows Pre-Quit Gate

Restart & Update quits only once nothing else runs from the install
directory: Windows Installer replaces an in-use file only at the next
reboot, so the relaunch would start the old build. :mod:`win_processes`
says who holds it; this module acts on the answer, on the main thread:

- another Mixar window or any other program is the user's to close: the
  "Close other apps to update" toast names them;
- idle, identified internal workers can be ended; active jobs appear by
  name during a short cancellable wait. If they continue, leave them
  running and ask the user to try again after they finish;
- a Mixar connector (the python an AI app such as Claude or Codex keeps
  running as its MCP server, or one whose AI app is gone) holds no user
  work and is stale once Mixar restarts, so it is ended — but only once
  the two checks above have let the update go ahead, never while the
  update then stops anyway or on every poll of a background wait. One
  that cannot be ended is named.

Other platforms pass straight through. :func:`silent_blocker` asks the
same question for an install on quit or at launch, on every platform,
without acting on the answer.
"""

import os
import sys
import time

import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_, rpt_

from ..constants import BACKGROUND_POLL_S, BACKGROUND_WAIT_MAX_S, InstallState
from .state import get_update_state

logger = get_logger(__name__)

# apply_and_restart's messages when it stopped here. The toast saying why
# is already up, so the caller must not replace it.
BLOCKED_BY_OTHER_APPS = n_("Close the apps listed in the notification, then try again")
WAITING_FOR_BACKGROUND = n_("Mixar will update once its background tasks finish")

# time.monotonic() when the current wait began; None while not waiting.
_wait_since = None
_wait_names = ()


def _is_windows() -> bool:
    return os.name == "nt"


def _holders(install_dir):
    from . import win_processes

    return win_processes.blocking_apps(install_dir, os.getpid())


def _silent_holders(install_dir):
    """Holders an install nobody watches waits on: not this process's own
    descendants, which end as it quits; raises when the table is unknown."""
    from . import win_processes

    return win_processes.blocking_apps(install_dir, os.getpid(), descendants=False, strict=True)


def _end_holders(holders):
    from . import win_processes

    remaining = []
    for holder in holders:
        live = holder.kind == win_processes.CONNECTOR
        what = "Mixar connector of %s" % holder.name if live else holder.name
        if win_processes.terminate(holder):
            logger.info("Ended %s (pid %s)", what, holder.pid)
        else:
            logger.warning("Could not end %s (pid %s)", what, holder.pid)
            remaining.append(holder if live else holder._replace(kind=win_processes.OTHER))
    return remaining


def _stop() -> None:
    global _wait_since, _wait_names
    _wait_since, _wait_names = None, ()


def is_waiting() -> bool:
    """True while Restart & Update waits for Mixar's background work."""
    return _wait_since is not None


def waiting_for():
    return ", ".join(_wait_names)


def _worker_actions(holders):
    from mixar.modules.common.render_worker import active_worker_jobs
    from mixar.modules.local_models.core import server_supervisor
    from . import win_processes as wp

    render_workers = active_worker_jobs()
    server = server_supervisor.current()
    closable, end, active = [], [], []
    for holder in holders:
        if holder.kind in wp.ENDED_BY_UPDATE:
            end.append(holder)
        elif holder.kind in wp.USER_CLOSABLE:
            closable.append(holder)
        elif server and holder.pid == server["pid"]:
            continue  # Stopped through its supervisor below.
        elif holder.pid in render_workers and holder.created is not None:
            name = rpt_("Render worker")
            if render_workers[holder.pid]:
                active.append(name)
            else:
                end.append(holder._replace(name=name))
        elif holder.kind == wp.INTERNAL_PREVIEW:
            name = rpt_("Asset preview worker")
            if getattr(getattr(bpy.context.window_manager, "mixie_training_progress", None),
                       "is_training", False) is True:
                active.append(name)
            else:
                end.append(holder._replace(name=name))
        elif holder.kind == wp.INTERNAL_RENDER:
            end.append(holder._replace(name=rpt_("Render worker")))
        else:
            # Unknown windowless processes may be user-launched CLI jobs.
            closable.append(holder._replace(kind=wp.OTHER))
    if server and any(getattr(s, "mixie_run_open", False)
                      or getattr(s, "mixie_chat_state", "") in ("BUSY", "MODIFYING")
                      for s in bpy.data.scenes):
        active.append(rpt_("Local model server"))
    return closable, end, tuple(sorted(set(active))), server


def check(eligibility) -> str:
    """May the install go ahead? Main thread.

    Returns ``""`` when it may; otherwise the toast saying why is up and
    the value is apply_and_restart's message. Connectors are ended only
    on the way to ``""``: the AI app would lose its MCP server for nothing
    if the update then stopped, and a background wait polls this every
    BACKGROUND_POLL_S while the user keeps working with that app.
    """
    global _wait_since, _wait_names
    if not _is_windows() or eligibility.location is None:
        return ""
    closable, end, active, server = _worker_actions(_holders(eligibility.location.target))
    if closable:
        _stop()
        from .toasts import push_close_apps_toast

        push_close_apps_toast(closable)
        return BLOCKED_BY_OTHER_APPS
    if active:
        now = time.monotonic()
        if _wait_since is None:
            _wait_since = now
        if now - _wait_since >= BACKGROUND_WAIT_MAX_S:
            from .toasts import push_background_busy_toast

            _stop()
            push_background_busy_toast(", ".join(active))
            return BLOCKED_BY_OTHER_APPS
        if _wait_names != active:
            from .toasts import push_background_wait_toast

            _wait_names = active
            logger.info("Update waiting for %s", waiting_for())
            push_background_wait_toast()
        if not bpy.app.timers.is_registered(_poll):
            # Persistent: opening a file while waiting would otherwise drop
            # the timer and leave the wait toast up with nothing polling.
            bpy.app.timers.register(_poll, first_interval=BACKGROUND_POLL_S, persistent=True)
        return WAITING_FOR_BACKGROUND

    survivors = _end_holders(end)
    _stop()
    if survivors:
        from .toasts import push_close_apps_toast

        push_close_apps_toast(survivors)
        return BLOCKED_BY_OTHER_APPS
    if server:
        from mixar.modules.local_models.core import server_supervisor

        server_supervisor.stop_server()
    return ""


def silent_blocker(eligibility) -> str:
    """What keeps an install nobody is watching (on quit, at launch) from
    going ahead: comma-joined names, or ``""`` when nothing does.

    The same question :func:`check` answers, asked without anyone to ask:
    no toast, no wait, nothing ended. On both platforms this process's own
    children are left out: they end as it quits, and the helper still
    waits for anything left running from the install. Windows: every other
    holder but a Mixar connector (the helper ends those), so another Mixar
    and its background work (a windowless ``mixar.exe -b``) refuse.
    macOS: another Mixar or anything else running from the bundle
    (:mod:`mac_processes`). A process table that cannot be read refuses.
    """
    location = eligibility.location
    if location is None or not location.target:
        return "unknown install location"
    try:
        if _is_windows():
            from . import win_processes

            holders = [holder for holder in _silent_holders(location.target)
                       if holder.kind not in win_processes.ENDED_BY_UPDATE]
        elif sys.platform == "darwin":
            from . import mac_processes

            holders = mac_processes.blocking_apps(location.target, os.getpid())
        else:
            return "unsupported platform"
    except Exception:  # noqa: BLE001 - unknown is a refusal
        logger.warning("Could not read the process table", exc_info=True)
        return "process table unavailable"
    return ", ".join(sorted({holder.name for holder in holders}))


def reset() -> None:
    """The helper has started: nothing is waiting any more."""
    _stop()


def cancel_wait() -> None:
    """The waiting toast's Cancel: stop waiting. The update stays ready."""
    _stop()
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    info = get_update_state().update_info
    if info is not None:
        from .toasts import push_update_available_toast

        push_update_available_toast(info)


def _poll():
    """Timer: while waiting, re-check; continue the update once it is clear."""
    if _wait_since is None:
        return None
    state = get_update_state()
    if state.install_state is not InstallState.READY:
        _stop()
        return None
    try:
        from .installer import check_eligibility

        verdict = check(check_eligibility(state.update_info))
        if verdict == WAITING_FOR_BACKGROUND:
            return BACKGROUND_POLL_S
        if verdict:
            return None  # a program the user must close appeared; its toast is up
        return _continue()
    except Exception:  # noqa: BLE001 - a timer that raises is unregistered
        logger.error("Update background wait failed", exc_info=True)
        _stop()
        return None


def _continue():
    from .install_flow import apply_and_restart, open_restart_prompt

    if bpy.data.is_dirty:
        # Edits made while waiting must not be quit away: the restart
        # prompt owns the unsaved-work handling.
        open_restart_prompt()
        return None
    started, message = apply_and_restart()
    if message == WAITING_FOR_BACKGROUND:
        return BACKGROUND_POLL_S  # new background work started in between
    if not started and message != BLOCKED_BY_OTHER_APPS:
        from .toasts import refresh_update_toast

        refresh_update_toast()
    return None
