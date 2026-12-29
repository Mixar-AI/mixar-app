# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""The crash reporter's worker thread: breadcrumb, harvest, send.

The main thread only hands it a context snapshot (heartbeat) or an exception
report; every file read / write, keyring lookup and HTTP call happens here.

Sending needs all of: Share Usage Data on, a signed-in account, not a guest.
Until then crash files simply stay where they are and exceptions wait in
``pending.json``. Outcome of one POST:
- 2xx: handled, recorded in ``sent.json`` (never sent again);
- 401 / 403 / 429 / 5xx / network error: kept and retried, but not on every
  heartbeat: each such answer doubles the wait before the next network
  attempt, from one heartbeat (``TICK_S``) up to ``RETRY_MAX_S``. A report the
  server refuses because the account has not agreed to share usage data stays
  refused until the user changes that, so asking again every 30 s only adds
  load. A sent report resets the wait; so does a closed gate (signed out or
  Share Usage Data off), because whatever opens it again changes the answer;
- 422 for a crash report that carries the newer optional fields
  (``python_stack`` / ``python_thread``): sent once more without them, so an
  older backend that rejects them still gets the crash;
- any other 4xx: the server refuses it for good; recorded so it is not retried.

The same thread turns the freeze log into ``app.stall`` events and says why earlier
sessions ended (``app.unclean_exit``): ``freezes.py``.

A crash report's faulthandler dump (``pyfault.py``) is deleted once its report
is handled; the running session's own dump is emptied past
``PYFAULT_MAX_BYTES`` (Windows also dumps handled first-chance exceptions).

Crash files are harvested once per launch, and again whenever a render worker
crash log this session has not seen lands in ``mixar_render_worker_crashes``,
so a worker that crashes mid-session is reported in that session (the sent
ledger makes a re-harvest safe). At most ``MAX_REPORTS_PER_LAUNCH`` crash files
are handled per launch.
"""

from __future__ import annotations

import os
import threading
import time

from mixar.config.logging_config import get_logger

from ..constants import (
    ENDPOINT,
    MAX_REPORTS_PER_LAUNCH,
    PYFAULT_MAX_BYTES,
    REQUEST_TIMEOUT_S,
    RETRY_MAX_S,
    SESSION_MATCH_SLACK_S,
    TICK_S,
)
from . import freezes, harvest
from .store import Store

logger = get_logger(__name__)

SENT, LATER, REFUSED = "sent", "later", "refused"
# 422: refused, but maybe only for a field this backend does not know yet.
INVALID = "invalid"
# Optional report fields newer than the first backend schema.
NEWER_FIELDS = ("python_stack", "python_thread")
# The heartbeat timer never fires exactly on time. A retry is due this much
# early, or a wait of one heartbeat would skip every other beat at random.
RETRY_SLACK_S = 1.0


def default_gate() -> bool:
    """Consent on, signed in, not a guest (keyring read: worker thread only)."""
    try:
        from mixar.modules.common.analytics.preferences import is_enabled

        if not is_enabled():
            return False
        from mixar.modules.auth.core.auth import get_access_token

        if not get_access_token():
            return False
        from mixar.modules.auth.core.guest import is_guest

        return not is_guest()
    except Exception:  # noqa: BLE001 - unknown means "not now"
        return False


def default_device_id() -> str | None:
    try:
        from mixar.modules.auth.core.device import get_device_id

        return get_device_id()
    except Exception:  # noqa: BLE001
        return None


def default_send(payload: dict) -> str:
    """POST one report; the client stamps auth and x-telemetry-consent."""
    try:
        from mixar.modules.common.api.client import get_http_client

        response = get_http_client().post(
            ENDPOINT, json=payload, timeout=REQUEST_TIMEOUT_S, raise_for_status=False,
        )
    except Exception as exc:  # noqa: BLE001 - offline / TLS / timeout: try again later
        logger.debug("Crash report not sent yet: %s", type(exc).__name__)
        return LATER
    status = int(getattr(response, "status_code", 0) or 0)
    if 200 <= status < 300:
        return SENT
    if status in (0, 401, 403, 408, 429) or status >= 500:
        return LATER
    logger.debug("Crash report refused by the server (HTTP %s)", status)
    return INVALID if status == 422 else REFUSED


def _wire(payload: dict) -> dict:
    return {key: value for key, value in payload.items() if not key.startswith("_")}


class Reporter:
    def __init__(self, *, state_dir: str, temp_dirs: list[str], static: dict, report_dirs: list[str] | None = None,
                 own_pid: int | None = None, gate=default_gate, send=default_send, device_id=default_device_id,
                 stall_log_path: str | None = None, clock=time.monotonic):
        self.store = Store(state_dir)
        self.temp_dirs = list(temp_dirs)
        self.report_dirs = list(report_dirs or [])
        self.static = dict(static)
        self.own_pid = own_pid or os.getpid()
        self._gate = gate
        self._send = send
        self._device_id = device_id
        # Monotonic: a wall-clock change must not shorten or stretch a wait.
        self._clock = clock
        self._retry_wait = 0.0
        self._retry_at = 0.0
        self._attempt_at = 0.0
        self._started_at = time.time()
        self._current: dict = {}
        self._new_exceptions: list[dict] = []
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.harvest_done = False
        self._worker_seen: set[str] = set()
        self._handled = 0
        self._crashed_sessions: set[str] = set()
        self._exits_reported = False
        self.freezes = freezes.FreezeMonitor(stall_log_path, self.own_pid) if stall_log_path else None

    # Main-thread API (no I/O) ---------------------------------------------
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="MixarCrashReporter", daemon=True)
            self._thread.start()

    def heartbeat(self, current: dict) -> None:
        with self._lock:
            self._current = dict(current)
        self._wake.set()

    def enqueue_exception(self, payload: dict) -> None:
        with self._lock:
            self._new_exceptions.append(payload)
        self._wake.set()

    def current(self) -> dict:
        with self._lock:
            return dict(self._current)

    def stop(self, *, clean: bool) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if clean:
            self.store.remove_session(self.own_pid)

    # Worker ------------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - reporting never takes the app down
                logger.debug("Crash reporter tick failed: %s", exc)

    def tick(self) -> None:
        """One pass: breadcrumb, persist new exceptions, then send if allowed."""
        current = self.current()
        context = {**self.static, **current}
        breadcrumb = {"pid": self.own_pid, "started_at": self._started_at, "updated_at": time.time(),
                      "context": context}
        if self.freezes is not None:
            try:
                self.freezes.poll(context)
            except Exception as exc:  # noqa: BLE001 - the breadcrumb matters more
                logger.debug("Freeze log not read: %s", exc)
            breadcrumb["stalls"] = self.freezes.totals()
        self.store.write_session(self.own_pid, breadcrumb)
        with self._lock:
            fresh, self._new_exceptions = self._new_exceptions, []
        if fresh:
            self.store.add_pending(fresh)
        self.store.trim_pyfault(self.own_pid, PYFAULT_MAX_BYTES)
        # A render worker that crashed since the last harvest: harvest again.
        worker_files = harvest.worker_crash_files(self.temp_dirs)
        if self.harvest_done and worker_files - self._worker_seen:
            self.harvest_done = False
        if self.harvest_done and not self.store.pending():
            return
        if not self._gate():
            self._retry_wait = self._retry_at = 0.0
            return
        self._attempt_at = self._clock()
        if self._waiting():
            return
        device_id = self._device_id()
        if not device_id:
            return
        if not self.harvest_done:
            # Read before the harvest: once done it prunes these breadcrumbs.
            ended = [] if self._exits_reported else self.store.sessions(self.own_pid)
            self.harvest_done = self._send_crash_files(device_id, current, worker_files)
            if self.harvest_done and not self._exits_reported:
                self._report_exits(ended)
        # The same server just said "later" to a crash file: the queue waits too.
        if not self._waiting():
            self._send_pending(device_id)

    def _waiting(self) -> bool:
        """True while a "later" answer still holds back the next network attempt."""
        return self._attempt_at < self._retry_at - RETRY_SLACK_S

    def _post(self, wire: dict) -> str:
        """One POST, and what its answer means for the next attempt."""
        outcome = self._send(wire)
        if outcome == LATER:
            self._retry_wait = min(max(self._retry_wait * 2, TICK_S), RETRY_MAX_S)
            self._retry_at = self._attempt_at + self._retry_wait
        elif outcome == SENT:
            self._retry_wait = self._retry_at = 0.0
        return outcome

    def _send_crash_files(self, device_id: str, current: dict, worker_files: set[str]) -> bool:
        limit = MAX_REPORTS_PER_LAUNCH - self._handled
        reports = harvest.build_reports(
            temp_dirs=self.temp_dirs, report_dirs=self.report_dirs, store=self.store, own_pid=self.own_pid,
            device_id=device_id, static=self.static, current=current, limit=limit,
        ) if limit > 0 else []
        self._crashed_sessions |= {
            payload["context"].get("app_session_id") for payload in reports
            if payload.get("kind") == "native" and payload.get("context", {}).get("context_source") == "session"}
        complete = True
        for payload in reports:
            outcome = self._send_one(_wire(payload))
            if outcome == LATER:
                complete = False
                break
            self.store.mark_sent(payload["report_id"], REFUSED if outcome == INVALID else outcome)
            harvest.remove_pyfault(payload.get("_pyfault_path"))
            self._handled += 1
        harvest.remove_handled_worker_crashes(self.temp_dirs, self.store)
        if complete:
            self._worker_seen = set(worker_files)
            # Breadcrumbs only match crash files to a session; once every file
            # is handled, an ended session's breadcrumb has no further use.
            self.store.prune_ended_sessions(self.own_pid, SESSION_MATCH_SLACK_S)
            self.store.prune_orphan_pyfaults(self.own_pid, SESSION_MATCH_SLACK_S)
        return complete

    def _report_exits(self, ended: list[dict]) -> None:
        """Why earlier sessions ended, once the crash files that could explain them are read."""
        self._exits_reported = True
        if self.freezes is None:
            return
        try:
            freezes.report_ended_sessions(ended, log_path=self.freezes.path,
                                          crashed_ids=self._crashed_sessions, store=self.store)
        except Exception as exc:  # noqa: BLE001 - telemetry never stops crash reports
            logger.debug("Unclean exits not reported: %s", exc)

    def _send_one(self, wire: dict) -> str:
        """One POST; a 422 on a report with the newer fields is retried once without them."""
        outcome = self._post(wire)
        if outcome == INVALID and any(key in wire for key in NEWER_FIELDS):
            outcome = self._post({key: value for key, value in wire.items() if key not in NEWER_FIELDS})
        return outcome

    def _send_pending(self, device_id: str) -> None:
        handled = set()
        for payload in self.store.pending():
            report_id = payload.get("report_id")
            if not report_id:
                continue
            outcome = self._post(_wire({**payload, "device_id": device_id}))
            if outcome == LATER:
                break
            handled.add(report_id)
        self.store.remove_pending(handled)
