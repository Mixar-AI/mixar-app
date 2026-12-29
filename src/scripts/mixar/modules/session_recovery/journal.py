# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The recovery journal: one directory per running Mixar, on disk.

``<profile>/datafiles/mixar/recovery/<session>/`` holds ``manifest.json`` (what this launch
has to recover from), the save points (``sp-<seq>.mixar``) and ``lock``.
The lock is held for the whole life of the process; the OS drops it when the
process dies, however it dies, so a free lock on a directory whose manifest
says ``clean_exit: false`` is a session that crashed. A clean quit deletes
the directory.

No bpy here: everything is plain files, so the restore decision and the
crash-loop guard are unit-tested without Blender.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import errno
import json
import os
import shutil
import threading
import time
import uuid

MANIFEST = "manifest.json"
LOCK = "lock"
VERSION = 1
KEEP_SAVE_POINTS = 3
KEEP_SNAPSHOTS = 3
KEEP_LANDED_JOBS = 50
MAX_AGE_S = 14 * 24 * 3600          # a dead session idle for longer is pruned
DISMISSED_KEEP_S = 7 * 24 * 3600    # a resolved session's files stay this long


def recovery_root() -> str:
    """Fallback when the profile's data dir is unavailable (``runtime`` uses
    ``DATAFILES/mixar/recovery``); never Blender's session temp dir, which a
    clean quit purges."""
    return os.path.join(os.path.expanduser("~"), ".mixar", "recovery")


def new_session_id(now: float, pid: int) -> str:
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now))
    return f"{stamp}-{pid}-{uuid.uuid4().hex[:6]}"


# =============================================================================
# Files
# =============================================================================

def read_manifest(directory: str):
    """The manifest, or None when it is missing or unreadable."""
    try:
        with open(os.path.join(directory, MANIFEST), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def stage_manifest(directory: str, data: dict) -> str:
    """Sync a private file. The caller publishes it by same-directory rename."""
    path = os.path.join(directory, MANIFEST)
    tmp = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        return tmp
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def sync_directory(directory: str) -> None:
    """Order filename changes before retiring the prior durable generation."""
    if os.name == "nt":  # Windows uses write-through replacement below.
        return
    fd = os.open(directory or ".", os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(src, dst):
    if os.name == "nt":
        import ctypes
        move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
        move.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
        if not move(os.fsdecode(src), os.fsdecode(dst), 0x1 | 0x8):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.replace(src, dst)


def write_manifest(directory: str, data: dict) -> None:
    tmp = stage_manifest(directory, data)
    try:
        replace(tmp, os.path.join(directory, MANIFEST))
        sync_directory(directory)
    except BaseException:
        _remove(tmp)
        raise


def update_manifest(directory: str, **changes) -> dict | None:
    """Read, change, write. ``None`` values delete the key. Returns the result."""
    data = read_manifest(directory)
    if data is None:
        return None
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    write_manifest(directory, data)
    return data


def move_file(src: str, dst: str) -> None:
    """Never expose a partial destination or delete the only complete copy."""
    directory = os.path.dirname(dst)
    # A scanner may temporarily deny deletion even when read access works.
    # Only background publication may sleep. Legacy migration can run in UI.
    for delay in (0, 0.025, 0.075):
        if delay and threading.current_thread() is not threading.main_thread():
            time.sleep(delay)
        try:
            replace(src, dst)
        except OSError as exc:
            if exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17:
                break
        else:
            sync_directory(directory)
            return
    tmp = f"{dst}.{uuid.uuid4().hex}.tmp"
    try:
        with open(src, "rb") as source, open(tmp, "xb") as out:
            shutil.copyfileobj(source, out, 1 << 20)
            out.flush()
            os.fsync(out.fileno())
        replace(tmp, dst)
        sync_directory(directory)
    finally:
        _remove(tmp)
    _remove(src)


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# =============================================================================
# Liveness lock
# =============================================================================

def _lock_fd(fd: int) -> bool:
    """Take an exclusive non-blocking lock on ``fd``; False when held."""
    if os.name == "nt":
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock_fd(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def acquire_lock(directory: str):
    """Hold this session's lock; returns the fd to keep open, or None."""
    path = os.path.join(directory, LOCK)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    acquired = False
    try:
        if os.name == "nt" and os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")
        acquired = _lock_fd(fd)
        return fd if acquired else None
    finally:
        if not acquired:
            os.close(fd)


def is_locked(directory: str) -> bool:
    """True while the process that owns ``directory`` is alive."""
    path = os.path.join(directory, LOCK)
    try:
        fd = os.open(path, os.O_RDWR)
    except FileNotFoundError:
        return False
    except OSError:
        return True  # Access denied is not evidence of death.
    try:
        if _lock_fd(fd):
            _unlock_fd(fd)
            return False
        return True
    finally:
        os.close(fd)


# =============================================================================
# Listing and pruning
# =============================================================================

def list_sessions(root: str, alive=is_locked) -> list:
    """Every session directory with its manifest and liveness, sorted by name."""
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    sessions = []
    for name in names:
        directory = os.path.join(root, name)
        if not os.path.isdir(directory):
            continue
        manifest = read_manifest(directory)
        if manifest is None:
            continue
        manifest = dict(manifest)
        manifest["dir"] = directory
        manifest["session"] = manifest.get("session") or name
        manifest["alive"] = bool(alive(directory))
        sessions.append(manifest)
    return sessions


def _last_activity(manifest: dict) -> float:
    """When the session last recorded work; Mixar can stay open for weeks, so
    its launch time says nothing about how old that work is."""
    entries = [*(manifest.get("save_points") or []), *(manifest.get("snapshots") or []),
               manifest.get("project_saved") or {}]
    return max(float(manifest.get("started_at") or 0.0),
               *(float(entry.get("at") or 0.0) for entry in entries))


def prune(root: str, now: float, keep=(), alive=is_locked) -> list:
    """Delete dead session directories past their keep time; returns them."""
    removed = []
    try:
        names = os.listdir(root)
    except OSError:
        return removed
    for name in names:
        directory = os.path.join(root, name)
        if name in keep or not os.path.isdir(directory) or alive(directory):
            continue
        manifest = read_manifest(directory)
        if manifest is None:
            continue  # Neither failed reads nor a missing manifest authorize pruning.
        active_at = _last_activity(manifest)
        if not active_at:
            try:
                active_at = os.path.getmtime(directory)
            except OSError:
                continue
        age = now - active_at
        resolved_at = float(manifest.get("resolved_at") or 0.0)
        if age > MAX_AGE_S or (manifest.get("resolved") and now - resolved_at > DISMISSED_KEEP_S):
            shutil.rmtree(directory, ignore_errors=True)
            removed.append(directory)
    return removed


# =============================================================================
# The running session's journal
# =============================================================================

class Journal:
    """The manifest of THIS launch, kept in step with what is on disk."""

    def __init__(self, root: str, pid: int, app_version: str = "", now: float | None = None,
                 session: str = "", app_session_id: str = "", *, defer_cleanup: bool = False):
        now = time.time() if now is None else now
        # Only the GUI defers cleanup. The worker receives immutable paths, never
        # the journal, live manifest or Blender data.
        self._cleanup = (ThreadPoolExecutor(max_workers=1, thread_name_prefix="recovery-cleanup")
                         if defer_cleanup else None)
        self._next_seq = 1
        self.root = root
        self.session = session or new_session_id(now, pid)
        self.dir = os.path.join(root, self.session)
        os.makedirs(self.dir, exist_ok=True)
        self._lock_fd = acquire_lock(self.dir)
        if self._lock_fd is None:
            raise OSError("Recovery journal already in use")
        self.data = {
            "version": VERSION,
            "session": self.session,
            "pid": pid,
            "started_at": now,
            "app_version": app_version,
            # The process's telemetry id, so the next launch can name it.
            "app_session_id": app_session_id,
            "clean_exit": False,
            "document_path": "",
            "project_saved": None,
            "save_points": [],
            "snapshots": [],
            "inherited_points": [],
            "failed_points": [],
            "landed_jobs": [],
        }
        try:
            self.flush()
        except BaseException:
            os.close(self._lock_fd)
            self._lock_fd = None
            raise

    # -- persistence -------------------------------------------------------
    def flush(self) -> None:
        write_manifest(self.dir, self.data)

    @property
    def seq(self) -> int:
        return max((int(p.get("seq", 0)) for p in self.data["save_points"]), default=0)

    def _retire(self, points) -> None:
        """Only called after the manifest no longer refers to these files."""
        for point in points:
            path = point["file"]
            if self._cleanup is None:
                _remove(path)
            else:
                try:
                    self._cleanup.submit(_remove, path)
                except RuntimeError:
                    # Thread shutdown or exhaustion. Clean exit / prune will
                    # reclaim any unreferenced files with the session folder.
                    pass

    # -- save points ---------------------------------------------------------
    def reserve_sequence(self) -> int:
        seq = self._next_seq
        self._next_seq += 1
        return seq

    def add_save_point(self, src: str, *, now: float, reason: str, cost_s: float,
                       original_path: str, scenes=(), agent_scenes=(), jobs=()) -> dict:
        """Move the freshly written file in as the newest save point."""
        # A user save or document switch clears the list. Never recycle its
        # filenames while a delayed unlink might still be pending.
        seq = self.reserve_sequence()
        filename = f"sp-{seq}.mixar"
        dst = os.path.join(self.dir, filename)
        move_file(src, dst)
        record = {
            "file": dst,
            "seq": seq,
            "at": now,
            "reason": reason,
            "cost_s": round(float(cost_s), 4),
            "bytes": os.path.getsize(dst),
            "original_path": original_path or "",
            "scenes": list(scenes),
            "agent_scenes": list(agent_scenes),
            "jobs": list(jobs),
        }
        points = self.data["save_points"] + [record]
        kept = points[-KEEP_SAVE_POINTS:]
        try:
            write_manifest(self.dir, dict(self.data, save_points=kept))
        except OSError:
            # Preserve the previous fallback chain. On the same volume, also
            # put the new file back where native autosave discovery looks.
            try:
                os.replace(dst, src)
            except OSError:
                pass  # Keep the unfiled copy rather than lose it.
            raise
        self.data["save_points"] = kept
        self._retire(points[:-KEEP_SAVE_POINTS])
        self.release_inherited()
        return record

    def release_inherited(self) -> None:
        """Drop the crashed session a restore came from, once our own save
        point covers the restored document AND the restore is confirmed.
        Until then its older points are the fallbacks the crash-loop guard
        offers if the restored document crashes too."""
        proposed = dict(self.data)
        inherited = self.detach_inherited(proposed)
        if not inherited:
            return
        write_manifest(self.dir, proposed)
        self.data.update(proposed)
        self.retire_inherited(inherited)

    @staticmethod
    def detach_inherited(data):
        """Stage release in the same manifest as a confirmed replacement."""
        inherited = data.get("inherited_points") or []
        attempt = data.get("restore_attempt") or {}
        if not inherited or not data["save_points"] or (attempt and not attempt.get("confirmed")):
            return []
        data["inherited_points"] = []
        return inherited

    def retire_inherited(self, inherited):
        for source in {p.get("source_dir") or "" for p in inherited}:
            if not source or os.path.dirname(source) != self.root or source == self.dir:
                continue
            if self._cleanup is None:
                shutil.rmtree(source, ignore_errors=True)
            else:
                try:
                    self._cleanup.submit(shutil.rmtree, source, ignore_errors=True)
                except RuntimeError:
                    # Python may already have stopped executors at clean exit.
                    shutil.rmtree(source, ignore_errors=True)

    def add_snapshot(self, path: str, *, now: float, original_path: str) -> None:
        """A turn-checkpoint file: a free, older candidate (never copied)."""
        snaps = [s for s in self.data["snapshots"] if s.get("file") != path]
        snaps.append({"file": path, "at": now, "original_path": original_path or ""})
        self.set_fields(snapshots=snaps[-KEEP_SNAPSHOTS:])

    def note_user_save(self, path: str, *, now: float) -> None:
        """The artist saved: the project file is now the newest state."""
        retired = self.data["save_points"]
        proposed = dict(self.data, project_saved={"path": path, "at": now},
                        document_path=path, save_points=[])
        write_manifest(self.dir, proposed)
        self.data.update(proposed)
        self._retire(retired)

    def reset_document(self, path: str) -> None:
        """Another file was opened: what we held belonged to the one before."""
        retired = self.data["save_points"]
        self.data.update(document_path=path or "", document_since=time.time(), project_saved=None,
                         save_points=[], snapshots=[], inherited_points=[])
        self.flush()
        self._retire(retired)

    def set_inherited(self, points: list) -> None:
        self.data["inherited_points"] = list(points)
        self.flush()

    def note_job_landed(self, job_id: str, *, now: float) -> None:
        """A generation's result was imported: a candidate written after
        ``now`` holds it, so a restore of that file must not adopt the job
        again (it would import the result twice)."""
        landed = [j for j in self.data.get("landed_jobs") or [] if j.get("id") != job_id]
        landed.append({"id": job_id, "at": now})
        self.data["landed_jobs"] = landed[-KEEP_LANDED_JOBS:]
        self.flush()

    def set_fields(self, **fields) -> None:
        write_manifest(self.dir, dict(self.data, **fields))
        self.data.update(fields)

    # -- exit -------------------------------------------------------------------
    def close_clean(self) -> None:
        """Clean quit: nothing to recover, so nothing is kept."""
        inherited = self.data.get("inherited_points") or []
        if self._cleanup is not None:
            self._cleanup.shutdown(wait=True)
        if self._lock_fd is not None:
            _unlock_fd(self._lock_fd)
            try:
                os.close(self._lock_fd)
            except OSError:
                pass
            self._lock_fd = None
        shutil.rmtree(self.dir, ignore_errors=True)
        for point in inherited:
            source = point.get("source_dir") or ""
            if source and os.path.isdir(source) and os.path.dirname(source) == self.root:
                shutil.rmtree(source, ignore_errors=True)
