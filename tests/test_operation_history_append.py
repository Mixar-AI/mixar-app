# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression checks for the work done on each history append."""

import ast
import json
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from mixar.modules.operation_history import constants as C
from mixar.modules.operation_history.core import store
from tests.operation_history_fixtures import isolated_history  # noqa: F401


def test_runtime_tree_has_no_pytest_dependency():
    runtime = Path(store.__file__).parents[1]
    imports = []
    for source in runtime.rglob("*.py"):
        for node in ast.walk(ast.parse(source.read_bytes())):
            if isinstance(node, ast.ImportFrom):
                imports.append((source, node.module))
            if isinstance(node, ast.Import):
                imports.extend((source, name.name) for name in node.names)
    assert not [path for path, name in imports if (name or "").split(".")[0] == "pytest"]


def test_unfinished_prune_backs_off_without_marker_reads(history_dir, monkeypatch):
    clock = SimpleNamespace(time=lambda: 10 * 86400, monotonic=lambda: now)
    now = 1
    monkeypatch.setattr(store, "time", clock)
    attempts, reads = [], []
    check = store._pruned_today

    def sweep(*args):
        attempts.append(now)
        return len(attempts) == 2

    monkeypatch.setattr(store, "_sweep", sweep)
    monkeypatch.setattr(store, "_pruned_today", lambda *a: (reads.append(now), check(*a))[1])

    def append():
        store.record_operation("s", "append")
        store.flush()
        store._cleanup_thread.join(5)
        assert not store._cleanup_thread.is_alive()

    store.start_writer()
    append()
    assert attempts == [1] and not (history_dir / C.PRUNE_MARKER_FILE).exists()
    reads.clear()
    now += 60
    for _ in range(5):
        append()
    assert attempts == [1] and not reads
    store.reset_cache()  # loading a new file in the running GUI
    append()
    assert attempts == [1] and not reads
    now = 1 + C.PRUNE_RETRY_SECONDS
    append()
    assert attempts == [1, now] and check(10)
    reads.clear()
    now += C.PRUNE_RETRY_SECONDS
    append()
    assert len(attempts) == 2 and not reads
    clock.time = lambda: 11 * 86400
    append()
    assert len(attempts) == 3


@pytest.fixture
def log(history_dir, monkeypatch):
    monkeypatch.setattr(store, "_schedule_cleanup_once_per_day", lambda: None)
    return Path(store._ensure_dirs("s")) / C.OPERATIONS_FILE


def test_sequence_cache_miss_only_parses_the_tail(log, monkeypatch):
    with log.open("w") as f:
        for seq in range(1, 20001):
            f.write(json.dumps(dict(seq=seq, label="x" * 512)) + "\n")
    parsed = []
    loads = json.loads

    def count(row, *args, **kwargs):
        parsed.append(len(row))
        return loads(row, *args, **kwargs)

    monkeypatch.setattr(json, "loads", count)
    for seq in (20001, 20003):
        assert store.record_operation("s", "local").seq == seq
        assert 0 < sum(parsed) < 128 * 1024
        parsed.clear()
        with log.open("a") as f:
            f.write(json.dumps(dict(seq=seq + 1)) + "\n")


@pytest.mark.parametrize(("data", "expected"), [
    (b"", 1),
    (b'foreign\n[]\n{}\n{"seq":"?"}\n', 1),
    (b'{"seq":17}\n{"seq":999,"bad":"\xff', 18),
    (b'{"seq":42}\n{"seq":42}\n{"seq":40}\n{"seq":40}\n', 43),
    (b'{"seq":51}\n' + b'{"other":1}\n' * 20000, 52),
    (b'{"seq":63,"label":"' + b'x' * 200000 + b'"}', 64),
    (b'{"seq":73}\n{"torn":"' + b'x' * 200000, 74),
], ids=["empty", "foreign", "torn", "repeated", "foreign-blocks", "long-row", "long-torn"])
def test_sequence_uses_complete_numbered_rows(log, data, expected):
    log.write_bytes(data)
    assert store.record_operation("s", "new").seq == expected
    assert json.loads(log.read_bytes().splitlines()[-1])["seq"] == expected


def test_explicit_prune_does_not_queue_behind_blocked_writer(history_dir):
    started = threading.Event()
    released = threading.Event()
    timed_out = threading.Event()

    def blocked():
        started.set()
        if not released.wait(2):
            timed_out.set()

    store.start_writer()
    store._writer.submit(blocked)
    try:
        assert started.wait(2)
        assert store.cleanup_expired()["sessions"] == 0
        assert not timed_out.is_set()
    finally:
        released.set()


def test_first_complete_row_on_block_boundary_counts(log):
    tail = b'{"seq":123}\n{"seq":101}\n'.ljust(C.SEQUENCE_BLOCK_BYTES, b'\n')
    log.write_bytes(b'{"seq":99}\n' + tail)
    assert store.record_operation("s", "later").seq == 124


def test_unlocked_append_during_write_cannot_poison_cached_sequence(log, monkeypatch):
    # A timed-out peer can write after our read, before we cache the final stat.
    encode = json.dumps

    def interleave(*args, **kwargs):
        with log.open("ab") as peer:
            peer.write(b'{"seq":77}\n')
        return encode(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(json, "dumps", interleave)
        store.record_operation("s", "first")
    assert store.record_operation("s", "again").seq == 78


def test_busy_local_mutation_lock_defers_destructive_pass(log):
    log.write_bytes(b'{"seq":1,"ts":1}\n')
    # Even a writer that missed the kernel lock may own the in-process lock.
    # Bound the regression without leaving a blocked thread at teardown.
    release = threading.Event()
    held = threading.Event()

    def hold_local_lock():
        with store._lock:
            held.set()
            release.wait(2)

    owner = threading.Thread(target=hold_local_lock)
    owner.start()
    try:
        assert held.wait(2)
        assert store.cleanup_expired()["removed_records"] == 0
        assert log.exists()
    finally:
        release.set()
        owner.join(5)
    assert store.cleanup_expired()["removed_records"] == 1


def test_worker_start_failure_backs_off_without_losing_capture(history_dir, monkeypatch):
    starts = []
    start = threading.Thread.start

    def fail_cleanup(worker):
        if worker.name == "mixar-operation-history-cleanup":
            starts.append(worker)
            raise RuntimeError("can't start new thread")
        start(worker)

    monkeypatch.setattr(threading.Thread, "start", fail_cleanup)
    for _ in range(3):
        store.record_operation("s", "kept")
    assert len(starts) == 1
    assert len(store.read_operations("s")) == 3
