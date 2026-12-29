# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only session verdicts and the persistent cache of settled sessions."""

import json
import os
import time
from typing import Optional

from ..constants import CAT_UNDO, PRUNE_INDEX_FILE, PRUNE_ROWS_PER_PAUSE
from .store_io import replacement


def parse_row(raw) -> Optional[dict]:
    try:
        rec = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return rec if isinstance(rec, dict) else None


def row_time(rec: dict) -> float:
    return float(rec.get("ts", 0) or 0)


def verdict(ops_path: str, cutoff: float, undo_cutoff: float, pause: float) -> Optional[float]:
    """Return the first timestamp for a settled session, zero to revisit, or None to prune.

    Appends are chronological. Stopping at the first real operation can delay
    expiry after clock skew, but cannot cause an early deletion. The destructive
    pass rechecks the entire session because the reader races appends.
    """
    oldest = None
    newest = 0.0
    foreign = False
    with open(ops_path, "rb") as f:
        for count, line in enumerate(f, 1):
            rec = parse_row(line)
            if rec is None:
                foreign |= bool(line.strip())
            else:
                if oldest is None:
                    oldest = row_time(rec)
                    if oldest < cutoff:
                        return None
                if rec.get("category") != CAT_UNDO:
                    return oldest
                newest = max(newest, row_time(rec))
            if pause > 0 and count % PRUNE_ROWS_PER_PAUSE == 0:
                time.sleep(pause)
    return None if oldest is not None and not foreign and newest < undo_cutoff else 0.0


def fingerprint(st, directory=None):
    birth = getattr(st, "st_birthtime_ns", getattr(st, "st_birthtime", None))
    if birth is None and directory is not None:
        # Where birth time is unavailable, a changed directory entry also
        # invalidates the verdict in case unlink and recreate reused an inode.
        parent = directory.stat(follow_symlinks=False)
        birth = [parent.st_dev, parent.st_ino, parent.st_mtime_ns]
    return [st.st_dev, st.st_ino, birth, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def still_settled(entry, current, cutoff):
    if not isinstance(entry, list) or len(entry) != 2:
        return False
    oldest, saved = entry
    if not isinstance(oldest, (float, int)) or oldest < cutoff or not current[1]:
        return False
    if not isinstance(saved, list) or len(saved) != len(current):
        return False
    if not all(isinstance(value, int) for value in saved[3:]):
        return False
    # Device and inode (volume and file ID on Windows) survive appends.
    # Birth time, where exposed on macOS and Windows, also guards against
    # ID reuse. Linux ctime is a change time, not a creation time. Both
    # mtime and ctime can advance on append, so require exact times at
    # equal size and allow growth under the store's append-only contract.
    # Stat alone cannot prove prefix equality after an external overwrite.
    return saved == current or (
        saved[:3] == current[:3] and current[3] > saved[3] and current[4] >= saved[4]
    )


def load_settled(base: str) -> dict:
    try:
        with open(os.path.join(base, PRUNE_INDEX_FILE), "rb") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def save_settled(base: str, settled: dict) -> None:
    with replacement(os.path.join(base, PRUNE_INDEX_FILE)) as f:
        f.write(json.dumps(settled).encode())
