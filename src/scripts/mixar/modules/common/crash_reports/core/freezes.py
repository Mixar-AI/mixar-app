# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""From the freeze log to telemetry (``docs/modules/stall-monitor.md`` has the line formats).

``FreezeMonitor.poll`` reads what this process added to ``stalls.jsonl`` since the last poll,
keeps the session's totals and sends one ``app.stall`` per freeze of 2 s or more. A freeze counts
only when the native watcher saw it too: a laptop that slept also leaves an hours-long record,
but no ``freeze`` line.

A long wait inside the operating system's own event loop is left out too: on Windows the main
loop stands still for as long as the user drags the window by its title bar.

``unfinished_freeze`` answers the question the record cannot: did an earlier session end while
its window was frozen (the user force-quit it)?

Runs on the crash reporter's worker thread, except the last poll at quit, which the main thread
makes so a freeze just before the quit is counted. No ``bpy``.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime

from mixar.modules.common.utils import stall_log

# When the native watcher writes a line (FREEZE_MARKS_S and FREEZE_POLL_MS in wm_stall_monitor.cc).
MARKS_S = (2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300, 600, 1200)
WATCHER_LAG_MS = 1000
MAX_STALL_EVENTS = 20            # per session; the totals still count every one
MAX_READ_BYTES = 512 * 1024      # per poll: the log grows by at most about 3 KB/s
MAX_OPEN = 8
OS_LOOP = "phase:events"         # nothing of ours ran: a window drag, a native menu or dialog


def _new_totals() -> dict:
    return {"stalls_100ms": 0, "stalls_1s": 0, "stalls_2s": 0, "frozen_ms": 0, "longest_stall_ms": 0}


def _split_cause(text: str) -> tuple[str, str]:
    kind, _, name = text.partition(":")
    return kind, name


def _phase(index) -> str | None:
    return stall_log.PHASES[index] if isinstance(index, int) and 0 <= index < len(stall_log.PHASES) else None


def longest_possible_ms(awake_ms: int) -> int:
    """A freeze last seen at ``awake_ms`` ended before the watcher's next mark."""
    later = [mark * 1000 for mark in MARKS_S if mark * 1000 > awake_ms]
    return (later[0] + WATCHER_LAG_MS) if later else 24 * 3600 * 1000


def finished_stall(record: dict, frozen: dict, stacks: list[dict]) -> dict:
    """A freeze that ended: the record has the exact time, the watcher proves it was awake."""
    duration, awake = int(record.get("ms") or 0), int(frozen.get("awake_ms") or 0)
    slept = duration > longest_possible_ms(awake)
    kind, name = _split_cause(stall_log.culprit(record))
    return {
        "outcome": "recovered", "duration_ms": awake if slept else duration, "duration_is_minimum": slept,
        "cause_kind": kind, "cause_name": name, "phase": stall_log.dominant_phase(record),
        "names": [crumb.get("n", "") for crumb in record.get("top") or []],
        "stacks": stacks, "job_running": bool(record.get("job")), "uptime_s": int(record.get("up") or 0),
    }


def unfinished_stall(frozen: dict, stacks: list[dict], *, outcome: str) -> dict:
    """A freeze the process never came out of: the last mark is the least it lasted."""
    scopes = frozen.get("scopes") or []
    phase = _phase(frozen.get("phase"))
    kind, name = (scopes[-1].get("k"), scopes[-1].get("n")) if scopes else ("phase", phase)
    return {
        "outcome": outcome, "duration_ms": int(frozen.get("awake_ms") or 0), "duration_is_minimum": True,
        "cause_kind": kind, "cause_name": name, "phase": phase,
        "names": [scope.get("n", "") for scope in scopes], "stacks": stacks,
    }


def _epoch(stamp) -> float:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def unfinished_freeze(rows: list[dict], session: dict) -> tuple[dict, list[dict]] | None:
    """The last ``freeze`` line of an ended session (with its Python stacks) when the main loop
    never moved past it. ``rows`` is the whole log; the start time guards against a reused pid."""
    pid, started = session.get("pid"), float(session.get("started_at") or 0) - 1.0
    own = [row for row in rows if row.get("pid") == pid and _epoch(row.get("t")) >= started]
    frozen = next((row for row in reversed(own) if row.get("kind") == "freeze"), None)
    if frozen is None:
        return None
    iteration = int(frozen.get("it") or 0)
    if any("ms" in row and int(row.get("it") or 0) >= iteration for row in own):
        return None
    return frozen, [row for row in own if row.get("kind") == "py_stack" and row.get("it") == iteration]


class FreezeMonitor:
    """This process's freezes, read from the shared log."""

    def __init__(self, path: str, own_pid: int, *, emit=None):
        self.path = path
        self.own_pid = own_pid
        self._emit = emit or _emit_stall
        self._offset = self._size(path)
        self._open: dict[int, dict] = {}
        self._stacks: dict[int, list[dict]] = {}
        self._totals = _new_totals()
        self._sent = 0
        self._lock = threading.Lock()

    @staticmethod
    def _size(path: str) -> int:
        try:
            return os.path.getsize(path)
        except OSError:
            return 0

    def _read(self, path: str, offset: int) -> tuple[bytes, int]:
        """Whole lines after ``offset`` and the offset behind them."""
        try:
            with open(path, "rb") as handle:
                handle.seek(offset)
                data = handle.read(MAX_READ_BYTES)
        except OSError:
            return b"", offset
        end = data.rfind(b"\n") + 1
        if not end and len(data) == MAX_READ_BYTES:
            return b"", offset + len(data)
        return data[:end], offset + end

    def _new_rows(self) -> list[dict]:
        data = b""
        if self._size(self.path) < self._offset:      # rotated: finish the old file first
            data, _ = self._read(self.path + ".1", self._offset)
            self._offset = 0
        more, self._offset = self._read(self.path, self._offset)
        rows = stall_log.parse_lines((data + more).decode("utf-8", errors="replace").splitlines())
        return [row for row in rows if row.get("pid") == self.own_pid]

    def poll(self, context: dict | None = None) -> None:
        """Read, count, send. ``context`` is the reporter's snapshot of the machine and file."""
        with self._lock:
            stalls = [stall for row in self._new_rows() if (stall := self._take(row)) is not None]
        for stall in stalls:
            if self._sent < MAX_STALL_EVENTS:
                self._sent += 1
                self._emit(stall, context or {})

    def _take(self, row: dict) -> dict | None:
        iteration = int(row.get("it") or 0)
        kind = row.get("kind")
        if kind in stall_log.LINE_KINDS:
            if kind == "freeze":
                self._open[iteration] = row
            else:
                self._stacks.setdefault(iteration, []).append(row)
            for held in (self._open, self._stacks):
                while len(held) > MAX_OPEN:
                    held.pop(min(held))
            return None
        frozen, stacks = self._open.pop(iteration, None), self._stacks.pop(iteration, [])
        duration = int(row.get("ms") or 0)
        if frozen is None and duration > MARKS_S[0] * 1000 + WATCHER_LAG_MS:
            return None                               # the computer slept
        if stall_log.culprit(row) == OS_LOOP:
            return None
        stall = finished_stall(row, frozen, stacks) if frozen is not None else None
        self._count(stall["duration_ms"] if stall else duration)
        return stall

    def _count(self, duration_ms: int) -> None:
        totals = self._totals
        totals["stalls_100ms"] += 1
        totals["stalls_1s"] += duration_ms >= 1000
        totals["stalls_2s"] += duration_ms >= 2000
        totals["frozen_ms"] += duration_ms
        totals["longest_stall_ms"] = max(totals["longest_stall_ms"], duration_ms)

    def totals(self) -> dict:
        with self._lock:
            return dict(self._totals)


def _emit_stall(stall: dict, context: dict) -> None:
    from mixar.modules.common.analytics.stability_events import capture_stall

    capture_stall(stall, context)


def report_ended_sessions(sessions: list[dict], *, log_path: str, crashed_ids: set, store,
                          pid_alive=None) -> int:
    """One ``app.unclean_exit`` per earlier session that never quit normally, plus the freeze it
    ended in. The crash reporter's ledger remembers each, so a later launch stays quiet."""
    from mixar.modules.common.analytics import stability_events

    from .report import report_id_for

    if pid_alive is None:
        from mixar.modules.session_recovery.liveness import pid_alive
    rows, reported = None, 0
    for session in sessions:
        app_session = (session.get("context") or {}).get("app_session_id")
        pid = session.get("pid")
        if not app_session or not isinstance(pid, int) or pid_alive(pid):
            continue                                  # still open: another Mixar window
        ledger_id = report_id_for("exit", str(app_session))
        if store.is_sent(ledger_id):
            continue
        if rows is None:
            rows = [row for path in (log_path + ".1", log_path) for row in stall_log.read_rows(path)]
        crashed, frozen = app_session in crashed_ids, unfinished_freeze(rows, session)
        if frozen is not None:
            stall = unfinished_stall(*frozen, outcome="crashed" if crashed else "killed")
            stability_events.capture_stall(stall, session.get("context"), crashed_session=session)
        stability_events.capture_unclean_exit(
            session, "crash" if crashed else "freeze" if frozen is not None else "unknown")
        store.mark_sent(ledger_id)
        reported += 1
    return reported
