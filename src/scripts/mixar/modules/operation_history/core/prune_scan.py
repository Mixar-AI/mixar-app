# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The read-only half of the store prune: judge a session without the store lock.

Never touches bpy and never changes a session file; the store rewrites under its lock.
"""

import json
import os
import time
from typing import Optional

from ..constants import CAT_UNDO, PRUNE_INDEX_FILE, PRUNE_ROWS_PER_PAUSE


def parse_row(raw: str) -> Optional[dict]:
    """A parsed row, or None for a torn or foreign line (kept as written, never judged)."""
    try:
        rec = json.loads(raw)
    except Exception:
        return None
    return rec if isinstance(rec, dict) else None


def row_time(rec: dict) -> float:
    return float(rec.get("ts", 0) or 0)


def verdict(ops_path: str, cutoff: float, undo_cutoff: float, pause: float) -> Optional[float]:
    """Judge a session by reading it, without the store lock and without changing it.

    Returns the oldest row's time when the session keeps every row for as long as that
    time stays in the retention window, 0.0 when it keeps every row for now, and None
    when it must be pruned under the lock. Rows are appended in time order, so the
    first parsed row is the oldest: while it is in the window no row has expired, and
    the undo-only rule fails at the first row of another category, which ends the
    read. Timestamps that break the order only delay a prune until the first row
    itself expires; they never drop a row early. A row torn by a concurrent append
    does not parse and is skipped. A long run of undo rows is read in short slices
    so the main thread gets the interpreter between them.
    """
    oldest = None
    newest = 0.0
    rows = 0
    with open(ops_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            rec = parse_row(line.strip()) if line.strip() else None
            if rec is None:
                continue
            if oldest is None:
                oldest = row_time(rec)
                if oldest < cutoff:
                    return None
            if rec.get("category") != CAT_UNDO:
                return oldest
            newest = max(newest, row_time(rec))
            rows += 1
            if pause > 0 and rows % PRUNE_ROWS_PER_PAUSE == 0:
                time.sleep(pause)
    return None if rows and newest < undo_cutoff else 0.0


def load_settled(base: str) -> dict:
    """Sessions an earlier prune settled, with their oldest row's time. Appends only
    add newer rows, so such a session needs no read until that time leaves the window."""
    try:
        with open(os.path.join(base, PRUNE_INDEX_FILE), "r", encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): float(v) for k, v in data.items()}
    except Exception:
        return {}  # Missing or unreadable: every session is read once and listed again.


def save_settled(base: str, settled: dict) -> None:
    try:
        path = os.path.join(base, PRUNE_INDEX_FILE)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(settled, f)
        os.replace(path + ".tmp", path)
    except Exception:
        pass
