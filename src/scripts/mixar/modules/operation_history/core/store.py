# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Per-session local-directory store: operations.jsonl + scripts/. Trusted (full I/O).

Never raises into callers — capture/recording is best-effort and must never break a
script execution or a UI action.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import wraps
import json
import os
import re
import tempfile
import threading
import time
import uuid
from typing import Optional

from ..constants import (
    CLEANUP_MAX_AGE_DAYS, DEFAULT_DATA_SUBDIR, ENV_BASE_DIR, MAX_LIST_RESULTS,
    MAX_SCRIPT_CHARS, MODULE_DIR_NAME, NO_SESSION, OPERATIONS_FILE, PRUNE_MARKER_FILE,
    PENDING_SCRIPTS_FILE, PRUNE_INDEX_FILE, PRUNE_LOCK_FILE, PRUNE_PAUSE_SECONDS,
    PRUNE_RETRY_SECONDS, SCRIPTS_SUBDIR, SEQUENCE_BLOCK_BYTES, UNDO_ONLY_MAX_AGE_DAYS,
    WRITE_LOCK_FILE,
)
from . import prune_apply, prune_scan, store_io
from .record import OperationRecord, build_manual_record

_lock = threading.Lock()
_writer_lock = threading.Lock()
_writer = None
_standalone = None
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
    global _writer, _standalone, _tail
    with _writer_lock:
        workers = (_writer, _standalone)
        _writer = _standalone = _tail = None
    for worker in workers:
        if worker:
            worker.shutdown(wait=True)


def _off_main(fn):
    """Keep standalone calls synchronous without taking file locks on the caller's main thread."""
    @wraps(fn)
    def run(*args, **kwargs):
        global _standalone
        if threading.current_thread() is not threading.main_thread():
            return fn(*args, **kwargs)
        # Never queue a synchronous call behind GUI work that might itself
        # need the caller to return. Only the main thread uses this executor.
        with _writer_lock:
            if _standalone is None:
                _standalone = ThreadPoolExecutor(1, thread_name_prefix="mixar-history-sync")
            task = _standalone.submit(fn, *args, **kwargs)
        return task.result()
    return run


_seq_cache: dict = {}
_cleanup_lock = threading.Lock()
_cleanup_schedule = {}  # base -> (UTC day, monotonic retry deadline or infinity)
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
    return re.sub(r"[^A-Za-z0-9._-]", "_", (s or NO_SESSION)[:128])


def session_dir(session_id: str) -> str:
    name = _safe(session_id)
    if name.rstrip(".").lower() in {"", PRUNE_MARKER_FILE, PRUNE_INDEX_FILE, PRUNE_LOCK_FILE, WRITE_LOCK_FILE}:
        name = "~" + name
    return os.path.join(_base_dir(), name)


def _ops_path(session_id: str) -> str:
    return os.path.join(session_dir(session_id), OPERATIONS_FILE)


def _ensure_dirs(session_id: str, folder=None) -> str:
    folder = folder or session_dir(session_id)
    scripts = os.path.join(folder, SCRIPTS_SUBDIR)
    if not os.path.isdir(scripts):
        os.makedirs(scripts, exist_ok=True)
    return folder


def _prune_session(base, entry, cutoff, undo_cutoff, stats, pause, known, settled):
    if not entry.is_dir(follow_symlinks=False):
        store_io.remove_abandoned(entry)
        return
    sid = entry.name
    if prune_apply.is_remnant(sid):
        prune_apply.remove_remnant(entry.path, stats)
        return
    # Check only the session root, never enumerate its scripts.
    retry = False
    with os.scandir(entry.path) as children:
        for child in children:
            store_io.remove_abandoned(child)
            if child.name == PENDING_SCRIPTS_FILE:
                retry = True
    path = os.path.join(entry.path, OPERATIONS_FILE)
    try:
        current = prune_scan.fingerprint(os.stat(path), entry)
    except FileNotFoundError:
        return
    stats["sessions"] += 1
    if not retry and sid in known and prune_scan.still_settled(known[sid], current, cutoff):
        settled[sid] = [known[sid][0], current]
        return
    verdict = prune_scan.verdict(path, cutoff, undo_cutoff, pause)
    if retry or verdict is None:
        with store_io.exclusive(base, WRITE_LOCK_FILE) as acquired:
            # A timed-out local writer can hold _lock without the kernel
            # lock. Defer rather than wait for it while owning the file gate.
            if not acquired or not _lock.acquire(blocking=False):
                raise TimeoutError
            try:
                if retry:
                    prune_apply.retry_scripts(path, os.path.join(entry.path, PENDING_SCRIPTS_FILE))
                if verdict is None:
                    _seq_cache.pop(path, None)
                    prune_apply.apply(path, cutoff, undo_cutoff, stats)
            finally:
                _lock.release()
    if verdict:
        settled[sid] = [verdict, current]
    if pause > 0:
        time.sleep(pause)


def _sweep(base, cutoff, undo_cutoff, stats, pause):
    known = prune_scan.load_settled(base)
    settled = {}
    complete = True
    with os.scandir(base) as entries:
        for entry in entries:
            try:
                _prune_session(base, entry, cutoff, undo_cutoff, stats, pause, known, settled)
            except Exception:
                complete = False
    if settled != known:
        prune_scan.save_settled(base, settled)
    return complete


def cleanup_expired(max_age_days: int = CLEANUP_MAX_AGE_DAYS, *, now: Optional[float] = None,
                    undo_only_max_age_days: float = UNDO_ONLY_MAX_AGE_DAYS,
                    pause: Optional[float] = None) -> dict:
    """Run an explicit prune independently of the daily schedule."""
    return _run_prune(_base_dir(), max_age_days, undo_only_max_age_days, now, pause)


@_off_main
def _run_prune(base, max_age_days, undo_only_max_age_days, now, pause, day=None):
    """Prune by record time. Only a scheduled, fully successful run marks the day.

    The prune-only gate serializes sweeps including index publication. Writers
    never take it. The shared mutation lock covers only the destructive pass,
    never verdict reads, yields within long reads, or pauses between sessions.
    """
    stats = {"sessions": 0, "rewritten": 0, "removed_sessions": 0, "removed_records": 0}
    if max_age_days <= 0:
        return stats
    now = time.time() if now is None else now
    cutoff = now - max_age_days * 86400
    undo_cutoff = now - undo_only_max_age_days * 86400
    if pause is None:
        pause = PRUNE_PAUSE_SECONDS
    try:
        with store_io.exclusive(base, PRUNE_LOCK_FILE) as acquired:
            if not acquired or (day is not None and _pruned_today(day, base)):
                return stats
            complete = _sweep(base, cutoff, undo_cutoff, stats, pause)
            if complete and day is not None:
                with store_io.replacement(_prune_marker(base)) as marker:
                    marker.write(str(day).encode())
    except OSError:
        pass
    return stats


def _prune_marker(base=None) -> str:
    return os.path.join(base or _base_dir(), PRUNE_MARKER_FILE)


def _pruned_today(day: int, base=None) -> bool:
    try:
        with open(_prune_marker(base), "r", encoding="utf-8") as f:
            marker = f.read(32)
            return len(marker) < 32 and int(marker.strip()) == day
    except (OSError, ValueError):
        return False


def _prune_and_mark(day: int, base=None) -> None:
    try:
        _run_prune(base or _base_dir(), CLEANUP_MAX_AGE_DAYS, UNDO_ONLY_MAX_AGE_DAYS,
                   time.time(), PRUNE_PAUSE_SECONDS, day)
    except Exception:
        pass


def _scheduled_prune(day, base):
    _prune_and_mark(day, base)
    done = _pruned_today(day, base)
    retry = float("inf") if done else time.monotonic() + PRUNE_RETRY_SECONDS
    with _cleanup_lock:
        _cleanup_schedule[base] = (day, retry)


def _schedule_cleanup_once_per_day() -> None:
    global _cleanup_thread
    day = int(time.time() // 86400)
    base = _base_dir()
    with _cleanup_lock:
        last_day, retry = _cleanup_schedule.get(base, (None, 0))
        if last_day == day and time.monotonic() < retry:
            return
        if _cleanup_thread is not None and _cleanup_thread.is_alive():
            return
        if _pruned_today(day, base):
            _cleanup_schedule[base] = (day, float("inf"))
            return
        worker = threading.Thread(
            target=_scheduled_prune, args=(day, base), name="mixar-operation-history-cleanup", daemon=True)
        try:
            worker.start()
        except RuntimeError:
            # Maintenance failure must not drop the append that triggered it.
            _cleanup_schedule[base] = (day, time.monotonic() + PRUNE_RETRY_SECONDS)
        else:
            _cleanup_thread = worker


def _tail_blocks(f):
    """Yield complete lines per block, assembling a split row only once."""
    end = f.seek(0, os.SEEK_END)
    fragments = []
    while end:
        # Include the preceding delimiter if a row starts exactly at the boundary.
        start = max(0, end - SEQUENCE_BLOCK_BYTES - 1)
        f.seek(start)
        lines = f.read(end - start).split(b"\n")
        end = start
        if start and len(lines) == 1:
            fragments.append(lines[0])
            continue
        if fragments:
            lines[-1] += b"".join(reversed(fragments))
            fragments.clear()
        if start:
            # The first line may start in the preceding block.
            fragments.append(lines.pop(0))
        yield lines


def _next_seq(path, f):
    # Rewrites can shorten the log without renumbering retained records.
    # Reuse the high-water mark only for the exact file observed after our write.
    cached = _seq_cache.get(path)
    if cached and cached[0] == prune_scan.fingerprint(os.stat(path)):
        return cached[1] + 1
    # Locked appends assign increasing numbers and prune preserves order.
    # Older builds and lock-timeout appends can repeat or reorder numbers,
    # so take the maximum across the whole usable tail, not just its last row.
    # Arbitrary disorder outside that window cannot be detected cheaply.
    for lines in _tail_blocks(f):
        highest = None
        for line in lines:
            if not line:
                continue
            try:
                seq = int(json.loads(line)["seq"])
            except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
                continue
            highest = max(highest or 0, seq)
        if highest is not None:
            return highest + 1
    return 1


def append_operation(rec: OperationRecord, script_text: Optional[str] = None) -> OperationRecord:
    # The GUI builders transfer ownership of their detached lists and dicts.
    # Sequence and script_file are assigned by the writer on its private copy.
    global _tail
    try:
        with _writer_lock:
            if _writer is not None:
                _tail = _writer.submit(_append, replace(rec), script_text)
                return rec
        return _append(rec, script_text)
    except RuntimeError:
        return rec  # interpreter shutdown


@_off_main
def _append(rec, script_text):
    try:
        _schedule_cleanup_once_per_day()
        sid = rec.session_id or NO_SESSION
        rec.session_id = sid
        folder = session_dir(sid)
        path = os.path.join(folder, OPERATIONS_FILE)
        # On timeout capture still proceeds, but cannot establish a trusted cache entry.
        with store_io.exclusive(os.path.dirname(folder), WRITE_LOCK_FILE) as acquired, _lock:
            _ensure_dirs(sid, folder)
            with open(path, "a+b") as f:
                before = f.tell()
                rec.seq = _next_seq(path, f)
                if script_text is not None:
                    _write_script(os.path.join(folder, SCRIPTS_SUBDIR), rec, script_text)
                payload = json.dumps(rec.to_dict(), ensure_ascii=False).encode("utf-8") + b"\n"
                # Isolate a partial trailing row left by a crash or ENOSPC.
                if f.seek(0, os.SEEK_END):
                    f.seek(-1, os.SEEK_END)
                    if f.read(1) != b"\n":
                        payload = b"\n" + payload
                f.write(payload)
            if acquired:
                # A peer can time out and append between sequence assignment
                # and this stat. Never cache its bytes under our sequence.
                after = os.stat(path)
                if after.st_size == before + len(payload):
                    _seq_cache[path] = (prune_scan.fingerprint(after), rec.seq)
                else:
                    _seq_cache.pop(path, None)
    except Exception:
        pass  # best-effort
    return rec


def _write_script(scripts, rec, script_text):
    # Exclusive creation preserves orphaned scripts from failed appends.
    stem = "{:04d}_{}".format(rec.seq, _safe(rec.tool_name or "script"))
    name = stem + ".py"
    try:
        script = open(os.path.join(scripts, name), "x", encoding="utf-8")
    except FileExistsError:
        name = stem + "_" + uuid.uuid4().hex + ".py"
        script = open(os.path.join(scripts, name), "x", encoding="utf-8")
    with script:
        script.write(script_text)
    rec.script_file = "{}/{}".format(SCRIPTS_SUBDIR, name)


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
                if not isinstance(rec, dict):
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
            # Opening another document clears sequences, but is still the same launch.
            _tail = _writer.submit(_reset)
            return
    _reset()
    with _cleanup_lock:
        _cleanup_schedule.clear()


def _reset():
    with _lock:
        _seq_cache.clear()
