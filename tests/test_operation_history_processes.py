# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Coordinate real store users at the points where a stale decision could lose data."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from mixar.modules.operation_history import constants as C
from mixar.modules.operation_history.core import store
from tests.operation_history_fixtures import isolated_history  # noqa: E402,F401

_CHILD = """
import os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from operation_history.core import store, prune_scan
base = Path(store._base_dir())
store._schedule_cleanup_once_per_day = lambda: None
"""
_PRUNE = """
verdict = prune_scan.verdict
def observe(*args):
    (base / 'scanned').touch()
    return verdict(*args)
prune_scan.verdict = observe
(base / 'ready').touch()
store._prune_and_mark(int(time.time() // 86400))
"""
_APPEND = """
(base / 'ready').touch()
store.record_operation('s', 'late')
"""


@contextmanager
def _process(code):
    modules = Path(store.__file__).resolve().parents[2]
    with subprocess.Popen([sys.executable, "-c", _CHILD + code, str(modules)],
                          stdin=subprocess.PIPE) as child:
        try:
            yield child
            assert child.wait(timeout=10) == 0
        finally:
            if child.poll() is None:
                child.kill()


def _wait(path, child):
    deadline = time.monotonic() + 5
    while not path.exists():
        assert child.poll() is None and time.monotonic() < deadline
        time.sleep(0.005)


@pytest.fixture
def ops(history_dir, monkeypatch):
    monkeypatch.setattr(store, "_schedule_cleanup_once_per_day", lambda: None)
    folder = history_dir / "s"
    folder.mkdir()
    path = folder / C.OPERATIONS_FILE
    path.write_text(json.dumps(dict(seq=1, ts=1)) + "\n")
    return path


def _keep_one(ops):
    with ops.open("a") as f:
        f.write(json.dumps(dict(seq=2, ts=time.time())) + "\n")


def test_daily_prunes_serialize_and_recheck_marker(ops, tmp_path):
    _keep_one(ops)
    with _process("""
replace = os.replace
def stop_before_commit(src, dst):
    if Path(dst).name == 'operations.jsonl':
        (base / 'paused').touch()
        input()
    replace(src, dst)
os.replace = stop_before_commit
store._prune_and_mark(int(time.time() // 86400))
""") as first:
        _wait(tmp_path / "paused", first)
        with _process(_PRUNE) as second:
            _wait(tmp_path / "ready", second)
            time.sleep(0.15)
            first.stdin.write(b"go\n")
            first.stdin.flush()
    assert not (tmp_path / "scanned").exists()
    assert [r["seq"] for r in store.read_operations("s")] == [2]
    assert (tmp_path / C.PRUNE_MARKER_FILE).read_text() == str(int(time.time() // 86400))


def test_replacements_use_unique_local_paths(ops, tmp_path, monkeypatch):
    replace = os.replace
    seen = []

    def observe(src, dst):
        seen.append((Path(src), Path(dst)))
        replace(src, dst)

    monkeypatch.setattr(os, "replace", observe)
    for _ in range(2):
        fresh = tmp_path / "fresh"
        fresh.write_text(json.dumps(dict(seq=1, ts=1)) + "\n")
        replace(fresh, ops)
        _keep_one(ops)
        store.cleanup_expired()
        store.cleanup_expired()
    for target in (ops, tmp_path / C.PRUNE_INDEX_FILE):
        paths = [src for src, dst in seen if dst == target]
        assert len(paths) >= 2 and len(set(paths)) == len(paths)
        assert all(p.parent == target.parent and not p.exists() for p in paths)


@pytest.mark.parametrize("whole", [True, False])
def test_append_survives_destructive_pass(ops, tmp_path, monkeypatch, whole):
    import shutil

    if not whole:
        _keep_one(ops)
    module, name = (shutil, "rmtree") if whole else (os, "replace")
    real = getattr(module, name)
    with _process("input()\n" + _APPEND) as writer:
        def interleave(*args, **kwargs):
            if Path(args[0] if whole else args[1]) == (ops.parent if whole else ops):
                writer.stdin.write(b"go\n")
                writer.stdin.flush()
                _wait(tmp_path / "ready", writer)
                try:
                    writer.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    pass
            return real(*args, **kwargs)

        monkeypatch.setattr(module, name, interleave)
        assert store.cleanup_expired()["removed_records"] == 1
    rows = store.read_operations("s")
    assert [r.get("label") for r in rows] == (["late"] if whole else [None, "late"])


def test_other_writer_invalidates_cached_sequence(ops):
    store.record_operation("s", "local")
    with _process(_APPEND):
        pass
    store.record_operation("s", "again")
    assert [r["seq"] for r in store.read_operations("s")] == [1, 2, 3, 4]
    assert [r["label"] for r in store.read_operations("s", since_seq=3)] == ["again"]


def test_writer_throughput(ops):
    from statistics import median
    from mixar.modules.operation_history.core.record import build_manual_record

    count = 1000
    rec = build_manual_record(scene_delta=None, session_id="s", label="bench")
    elapsed = []
    store.start_writer()
    try:
        for _ in range(5):
            start = time.perf_counter()
            for _ in range(count):
                store.append_operation(rec)
            store.flush()
            elapsed.append((time.perf_counter() - start) * 1e6 / count)
    finally:
        store.stop_writer()
    assert len(store.read_operations("s", limit=0)) == 1 + 5 * count
    print(f"median {median(elapsed):.1f} us/append")
    assert median(elapsed) < 1000


def test_timeout_favors_capture_and_crash_releases_both_locks(ops, tmp_path, monkeypatch):
    from mixar.modules.operation_history.core import store_io

    monkeypatch.setattr(store_io, "LOCK_TIMEOUT_SECONDS", 0.1)
    with _process("""
from operation_history import constants as C
from operation_history.core import store_io
with store_io.exclusive(base, C.WRITE_LOCK_FILE) as locked:
    assert locked
    (base / 'ready').touch()
    input()
    with store_io.exclusive(base, C.PRUNE_LOCK_FILE) as gate:
        assert gate
        os._exit(0)
""") as holder:
        _wait(tmp_path / "ready", holder)
        start = time.monotonic()
        store.record_operation("s", "saved")
        store._prune_and_mark(int(time.time() // 86400))
        assert time.monotonic() - start < 2
        assert not (tmp_path / C.PRUNE_MARKER_FILE).exists()
        assert [r["seq"] for r in store.read_operations("s")] == [1, 2]
        holder.stdin.write(b"go\n")
        holder.stdin.flush()
    store._prune_and_mark(int(time.time() // 86400))
    assert [r["label"] for r in store.read_operations("s")] == ["saved"]
    assert (tmp_path / C.PRUNE_MARKER_FILE).is_file()


def test_writer_can_lock_during_undo_pause(ops, tmp_path):
    with _process("""
from operation_history import constants as C
path = base / 's' / C.OPERATIONS_FILE
import json
path.write_text((json.dumps(dict(category='UNDO', ts=time.time())) + '\\n') * C.PRUNE_ROWS_PER_PAUSE)
def pause(seconds):
    if not (base / 'paused').exists():
        (base / 'paused').touch()
        input()
time.sleep = pause
store.cleanup_expired(pause=0.01)
""") as prune:
        _wait(tmp_path / "paused", prune)
        store.record_operation("s", "during")
        assert store.read_operations("s")[-1]["label"] == "during"
        assert str(ops) in store._seq_cache
        prune.stdin.write(b"go\n")
        prune.stdin.flush()


def test_lock_acquisition_stays_off_main_thread(ops, monkeypatch):
    import threading
    from mixar.modules.operation_history.core import store_io

    threads = []
    lock = store_io._try_lock

    def observe(fd):
        threads.append(threading.current_thread())
        lock(fd)

    monkeypatch.setattr(store_io, "_try_lock", observe)
    store.record_operation("s", "standalone")
    store.cleanup_expired()
    store.start_writer()
    try:
        store.record_operation("s", "gui")
        store.flush()
    finally:
        store.stop_writer()
    assert len(threads) >= 4
    assert threading.main_thread() not in threads


def test_crashed_prune_leaves_only_identifiable_replacements(ops, tmp_path):
    # Kill the child with both replacements open, bypassing context cleanup.
    with _process("""
from operation_history.core.store_io import replacement
with replacement(base / '.prune_index') as index:
    with replacement(base / 's' / 'operations.jsonl') as log:
        (base / 'names').write_text(index.name + '\\n' + log.name)
        os._exit(0)
"""):
        pass
    abandoned = [Path(name) for name in (tmp_path / "names").read_text().splitlines()]
    assert all(path.exists() for path in abandoned)
    unrelated = [tmp_path / "tmp12345678", ops.parent / "other.tmp"]
    for path in unrelated:
        path.touch()
    _keep_one(ops)
    store.cleanup_expired()
    assert all(not path.exists() for path in abandoned)
    assert all(path.exists() for path in unrelated)


@pytest.mark.parametrize("mode", ["r", "a+b"])
def test_open_handle_during_replace_is_safe_and_retryable(ops, tmp_path, mode):
    _keep_one(ops)
    day = int(time.time() // 86400)
    with _process(f"""
from operation_history import constants as C
with (base / 's' / C.OPERATIONS_FILE).open({mode!r}) as handle:
    (base / 'ready').touch()
    input()
""") as holder:
        _wait(tmp_path / "ready", holder)
        store._prune_and_mark(day)
        rows = [row["seq"] for row in store.read_operations("s")]
        if os.name == "nt":
            assert rows == [1, 2] and not store._pruned_today(day)
            assert list(ops.parent.iterdir()) == [ops]
        else:
            assert rows == [2] and store._pruned_today(day)
        holder.stdin.write(b"go\n")
        holder.stdin.flush()
    store._prune_and_mark(day)
    assert store._pruned_today(day)
    assert [row["seq"] for row in store.read_operations("s")] == [2]


def test_two_handles_contend_even_for_an_empty_lock_file(tmp_path, monkeypatch):
    from mixar.modules.operation_history.core import store_io

    monkeypatch.setattr(store_io, "LOCK_TIMEOUT_SECONDS", 0)
    with store_io.exclusive(tmp_path, C.WRITE_LOCK_FILE) as first:
        assert first and (tmp_path / C.WRITE_LOCK_FILE).stat().st_size == 0
        with store_io.exclusive(tmp_path, C.WRITE_LOCK_FILE) as second:
            assert not second
    with store_io.exclusive(tmp_path, C.WRITE_LOCK_FILE) as third:
        assert third


def test_nonblocking_lock_retries_contention_only(monkeypatch):
    import errno
    from mixar.modules.operation_history.core import store_io

    attempts = []

    def try_once(fd):
        attempts.append(fd)
        if len(attempts) == 1:
            raise OSError(error, "lock")

    monkeypatch.setattr(store_io, "_try_lock", try_once)
    for error in (errno.EBADF, errno.EDEADLK, errno.EACCES if os.name == "nt" else errno.EWOULDBLOCK):
        attempts.clear()
        assert store_io._acquire(3) == (error in (errno.EACCES, errno.EWOULDBLOCK))


def test_windows_crt_calls_use_byte_zero_and_retry_eacces(monkeypatch):
    import errno
    from types import SimpleNamespace
    from mixar.modules.operation_history.core import store_io

    calls = []
    positions = []
    closed = []

    def locking(fd, mode, size):
        calls.append((fd, mode, size))
        if len(calls) == 1:
            raise OSError(errno.EACCES, "locked")

    crt = SimpleNamespace(locking=locking, LK_NBLCK=2, LK_UNLCK=0)
    fake_os = SimpleNamespace(name="nt", SEEK_SET=0, close=closed.append,
                              lseek=lambda *args: positions.append(args))
    monkeypatch.setitem(sys.modules, "msvcrt", crt)
    monkeypatch.setattr(store_io, "os", fake_os)
    monkeypatch.setattr(store_io, "_open_lock", lambda *args: 9)
    with store_io.exclusive("root", "gate") as held:
        assert held
    assert calls == [(9, 2, 1), (9, 2, 1), (9, 0, 1)]
    assert positions == [(9, 0, 0)] * 3
    assert closed == [9]
