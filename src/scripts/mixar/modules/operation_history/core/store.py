# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Per-session local-directory store: operations.jsonl + scripts/. Trusted (full I/O).

Never raises into callers — capture/recording is best-effort and must never break a
script execution or a UI action.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from typing import Optional

from ..constants import (
    CAT_UNDO, CLEANUP_MAX_AGE_DAYS, DEFAULT_DATA_SUBDIR, ENV_BASE_DIR, MAX_LIST_RESULTS,
    MAX_SCRIPT_CHARS, MODULE_DIR_NAME, NO_SESSION, OPERATIONS_FILE, PRUNE_MARKER_FILE,
    PRUNE_PAUSE_SECONDS, SCRIPTS_SUBDIR, UNDO_ONLY_MAX_AGE_DAYS,
)
from . import prune_scan
from .record import OperationRecord, build_manual_record

_lock = threading.Lock()
_writer_lock = threading.Lock()
_writer = None
_tail = None


def start_writer():
    """The GUI owns a single FIFO across tabs, including publish and undo rows."""
    global _writer
    with _writer_lock:
        if _writer is None:
            _writer = ThreadPoolExecutor(1, thread_name_prefix="mixar-history")


def flush():
    """Explicit queries must see every row previously accepted by the GUI."""
    with _writer_lock:
        tail = _tail
    if tail is not None:
        tail.result()


def stop_writer():
    global _writer, _tail
    with _writer_lock:
        writer, _writer, _tail = _writer, None, None
    if writer:
        writer.shutdown(wait=True)



_seq_cache: dict = {}
_last_cleanup_day: Optional[int] = None
_cleanup_thread: Optional[threading.Thread] = None


def _base_dir() -> str:
    override = os.environ.get(ENV_BASE_DIR)
    if override:
        return override
    try:
        home = os.path.expanduser("~")
        if home and os.path.isdir(home):
            return os.path.join(home, DEFAULT_DATA_SUBDIR, MODULE_DIR_NAME)
    except Exception:
        pass
    return os.path.join(tempfile.gettempdir(), MODULE_DIR_NAME)


def _safe(s: Optional[str]) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", s or NO_SESSION)[:128] or NO_SESSION


def session_dir(session_id: str) -> str:
    return os.path.join(_base_dir(), _safe(session_id))


def _ops_path(session_id: str) -> str:
    return os.path.join(session_dir(session_id), OPERATIONS_FILE)


def _ensure_dirs(session_id: str) -> str:
    d = session_dir(session_id)
    os.makedirs(os.path.join(d, SCRIPTS_SUBDIR), exist_ok=True)
    return d


def _script_path_for_record(session_id: str, rec: dict) -> Optional[str]:
    script_file = rec.get("script_file")
    if not script_file or os.path.isabs(script_file):
        return None
    normalized = os.path.normpath(script_file)
    if normalized == ".." or normalized.startswith(".." + os.sep):
        return None
    return os.path.join(session_dir(session_id), normalized)


def _session_ids() -> list:
    base = _base_dir()
    if not os.path.isdir(base):
        return []
    try:
        return [
            name for name in os.listdir(base)
            if os.path.isdir(os.path.join(base, name))
        ]
    except Exception:
        return []


def _prune_session(sid: str, ops_path: str, cutoff: float, undo_cutoff: float, stats: dict) -> list:
    """Rewrite one session without its expired rows; returns the scripts to delete.

    The caller holds the store lock, so the verdict is taken again here and an append
    to this session waits for the replace. Kept rows go straight to the replacement
    file, so memory stays flat for any size.
    """
    tmp_path = ops_path + ".tmp"
    removed_scripts = []
    parsed = kept = dropped = 0
    undo_only = True
    newest = 0.0
    try:
        with open(ops_path, "r", encoding="utf-8", errors="replace") as src, \
                open(tmp_path, "w", encoding="utf-8") as dst:
            for line in src:
                raw = line.strip()
                if not raw:
                    continue
                rec = prune_scan.parse_row(raw)
                if rec is not None:
                    parsed += 1
                    undo_only = undo_only and rec.get("category") == CAT_UNDO
                    newest = max(newest, prune_scan.row_time(rec))
                    if prune_scan.row_time(rec) < cutoff:
                        script_path = _script_path_for_record(sid, rec)
                        if script_path:
                            removed_scripts.append(script_path)
                        dropped += 1
                        continue
                dst.write(raw + "\n")
                kept += 1
        if parsed and undo_only and newest < undo_cutoff:
            # Markers alone describe nothing: the session goes whole, scripts included.
            shutil.rmtree(session_dir(sid), ignore_errors=True)
            _seq_cache.pop(sid, None)
            stats["removed_sessions"] += 1
            stats["removed_records"] += parsed
            return []
        if not dropped:
            return []
        stats["removed_records"] += dropped
        if kept:
            os.replace(tmp_path, ops_path)
            stats["rewritten"] += 1
        else:
            shutil.rmtree(session_dir(sid), ignore_errors=True)
            stats["removed_sessions"] += 1
        _seq_cache.pop(sid, None)
        return removed_scripts
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def cleanup_expired(max_age_days: int = CLEANUP_MAX_AGE_DAYS, *, now: Optional[float] = None,
                    undo_only_max_age_days: float = UNDO_ONLY_MAX_AGE_DAYS,
                    pause: float = PRUNE_PAUSE_SECONDS) -> dict:
    """Prune operation records and saved scripts older than ``max_age_days``.

    A session whose records are all undo/redo markers older than ``undo_only_max_age_days``
    is removed whole: it describes nothing (every undo in a fresh scene used to open one).
    A session with nothing to prune costs a short read once and no read after that until
    its oldest record expires, and a file is rewritten only when a record was dropped.
    Safe to run off the main thread: sessions are read without the store lock, one that
    needs pruning is read again and rewritten under it, and nothing here touches bpy.
    ``pause`` is slept between sessions and inside long reads so the worker hands the
    interpreter back to the main thread instead of holding it. Uses JSONL
    record timestamps rather than platform-specific birth times, so it behaves
    consistently on macOS and Windows. Best-effort: failures are ignored by design.
    Returns counts for tests and logs.
    """
    stats = {"sessions": 0, "rewritten": 0, "removed_sessions": 0, "removed_records": 0}
    if max_age_days <= 0:
        return stats
    now = time.time() if now is None else now
    cutoff = now - (max_age_days * 86400)
    undo_cutoff = now - (undo_only_max_age_days * 86400)
    known = prune_scan.load_settled(_base_dir())
    settled = {}
    for sid in _session_ids():
        ops_path = _ops_path(sid)
        if not os.path.isfile(ops_path):
            continue
        stats["sessions"] += 1
        if known.get(sid, 0.0) >= cutoff:
            settled[sid] = known[sid]
            continue
        try:
            verdict = prune_scan.verdict(ops_path, cutoff, undo_cutoff, pause)
            if verdict:
                settled[sid] = verdict
            elif verdict is None:
                with _lock:
                    removed_scripts = _prune_session(sid, ops_path, cutoff, undo_cutoff, stats)
                for script_path in removed_scripts:
                    try:
                        os.remove(script_path)
                    except Exception:
                        pass
        except Exception:
            pass
        if pause > 0:
            time.sleep(pause)
    if settled != known:
        prune_scan.save_settled(_base_dir(), settled)
    return stats


def _prune_marker() -> str:
    return os.path.join(_base_dir(), PRUNE_MARKER_FILE)


def _pruned_today(day: int) -> bool:
    try:
        with open(_prune_marker(), "r", encoding="utf-8") as f:
            return int(f.read().strip() or -1) == day
    except Exception:
        return False  # Missing or unreadable: prune.


def _prune_and_mark(day: int) -> None:
    """Worker body. The marker is written only after a prune that ran to its end,
    so one cut short by quitting runs again at the next launch."""
    try:
        cleanup_expired()
        os.makedirs(_base_dir(), exist_ok=True)
        with open(_prune_marker(), "w", encoding="utf-8") as f:
            f.write(str(day))
    except Exception:
        pass


def _schedule_cleanup_once_per_day() -> None:
    """Run the prune on a daemon thread the first time the store is written each day.

    Inline in the first append it held the main thread for the whole store. On a
    worker it still competes for the interpreter, so it runs once a day across
    launches (a marker in the store), not once per launch.
    """
    global _last_cleanup_day, _cleanup_thread
    day = int(time.time() // 86400)
    if _last_cleanup_day == day:
        return
    if _cleanup_thread is not None and _cleanup_thread.is_alive():
        return
    _last_cleanup_day = day
    if _pruned_today(day):
        return
    _cleanup_thread = threading.Thread(
        target=_prune_and_mark, args=(day,), name="mixar-operation-history-cleanup", daemon=True)
    _cleanup_thread.start()


def _next_seq(session_id: str) -> int:
    if session_id not in _seq_cache:
        # Resume from the highest retained seq, NOT the line count: after
        # cleanup_expired prunes old records the file has fewer lines than
        # the max seq, so counting would hand out numbers that collide with
        # retained records and fall below callers' since_seq high-watermark
        # (silently hiding every new operation from pagination).
        n = 0
        p = _ops_path(session_id)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            seq = int(json.loads(line).get("seq", 0) or 0)
                        except Exception:
                            continue
                        if seq > n:
                            n = seq
            except FileNotFoundError:
                pass  # Only a missing file can safely restart at zero.
        _seq_cache[session_id] = n
    _seq_cache[session_id] += 1
    return _seq_cache[session_id]


def append_operation(rec: OperationRecord, script_text: Optional[str] = None) -> OperationRecord:
    # The GUI builders transfer ownership of their detached lists and dicts.
    # Sequence and script_file are assigned by the writer on its private copy.
    global _tail
    try:
        with _writer_lock:
            if _writer is not None:
                _tail = _writer.submit(_append, replace(rec), script_text)
                return rec
    except RuntimeError:
        pass  # interpreter shutdown
    return _append(rec, script_text)


def _append(rec, script_text):
    try:
        _schedule_cleanup_once_per_day()
        with _lock:
            sid = rec.session_id or NO_SESSION
            rec.session_id = sid
            _ensure_dirs(sid)
            rec.seq = _next_seq(sid)
            if script_text is not None:
                # A failed JSONL append can leave an orphan. A prune can also
                # release its lock before deleting scripts with a reused seq.
                stem = "{:04d}_{}".format(rec.seq, _safe(rec.tool_name or "script"))
                fname = stem + ".py"
                folder = os.path.join(session_dir(sid), SCRIPTS_SUBDIR)
                try:
                    script = open(os.path.join(folder, fname), "x", encoding="utf-8")
                except FileExistsError:
                    fname = stem + "_" + uuid.uuid4().hex + ".py"
                    script = open(os.path.join(folder, fname), "x", encoding="utf-8")
                with script as f:
                    f.write(script_text)
                rec.script_file = "{}/{}".format(SCRIPTS_SUBDIR, fname)
            payload = json.dumps(rec.to_dict(), ensure_ascii=False).encode("utf-8")
            with open(_ops_path(sid), "a+b") as f:
                # Isolate a partial trailing row left by a crash or ENOSPC.
                if f.tell():
                    f.seek(-1, os.SEEK_END)
                    if f.read(1) != b"\n":
                        f.write(b"\n")
                f.write(payload + b"\n")
    except Exception:
        pass  # best-effort
    return rec


def read_operations(session_id: str, *, limit: int = MAX_LIST_RESULTS, source=None,
                    kind=None, category=None, object_name=None, since_seq=None) -> list:
    flush()
    p = _ops_path(session_id)
    rows: list = []
    if not os.path.isfile(p):
        return rows
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if source and rec.get("source") != source:
                    continue
                if kind and rec.get("kind") != kind:
                    continue
                if category and rec.get("category") != category:
                    continue
                if since_seq is not None and rec.get("seq", 0) <= since_seq:
                    continue
                if object_name:
                    aff = rec.get("affected") or {}
                    delta = rec.get("scene_delta") or {}
                    names = set(aff.get("objects", []) or [])
                    for k in ("created", "modified", "deleted"):
                        names |= set(delta.get(k, []) or [])
                    if object_name not in names:
                        continue
                rows.append(rec)
    except Exception:
        return rows
    if limit and limit > 0:
        return rows[-limit:]
    return rows


def read_script(session_id: str, seq=None, op_id=None) -> Optional[str]:
    for rec in read_operations(session_id, limit=0):
        if (seq is not None and rec.get("seq") == seq) or (op_id is not None and rec.get("id") == op_id):
            sf = rec.get("script_file")
            if not sf:
                return None
            sp = os.path.join(session_dir(session_id), sf)
            try:
                with open(sp, "r", encoding="utf-8") as f:
                    return f.read()[:MAX_SCRIPT_CHARS]
            except Exception:
                return None
    return None


def record_operation(session_id: str, label: str, category: str = "OTHER", *,
                     op_idname=None, affected=None, scene_delta=None, instance_id="") -> OperationRecord:
    """Public emit API for other modules (e.g. paint) to log a semantic manual op."""
    rec = build_manual_record(
        scene_delta=scene_delta, op_idname=op_idname, label=label, category=category,
        affected=affected, session_id=session_id, instance_id=instance_id,
    )
    return append_operation(rec)


def reset_cache() -> None:
    global _tail
    with _writer_lock:
        if _writer is not None:
            _tail = _writer.submit(_reset)
            return
    _reset()


def _reset():
    global _last_cleanup_day
    with _lock:
        _seq_cache.clear()
        _last_cleanup_day = None
