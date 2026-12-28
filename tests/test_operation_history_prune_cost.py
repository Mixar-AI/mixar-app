# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The operation-history prune stays cheap on an up-to-date store and never loses a row."""

import json
import os
import sys
import threading
import time

import pytest

_scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src", "scripts"))
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)

from mixar.modules.operation_history import constants as C  # noqa: E402
from mixar.modules.operation_history.core import prune_scan, store  # noqa: E402
from mixar.modules.operation_history.core.record import build_manual_record  # noqa: E402
from tests.operation_history_fixtures import isolated_history  # noqa: E402,F401

DAY = 86400


def _rec(ts, category="OBJECT", seq=1, script=None):
    rec = {"category": category, "ts": ts, "seq": seq, "op_idname": "x"}
    if script:
        rec["script_file"] = f"scripts/{script}"
    return rec


def _write(history_dir, sid, lines):
    d = history_dir / sid
    (d / "scripts").mkdir(parents=True)
    text = "".join((line if isinstance(line, str) else json.dumps(line)) + "\n" for line in lines)
    (d / "operations.jsonl").write_text(text)
    return d


def _rows(d):
    return [json.loads(line) for line in (d / "operations.jsonl").read_text().splitlines()]


def _count_parses(monkeypatch):
    calls = []
    real = prune_scan.parse_row
    monkeypatch.setattr(prune_scan, "parse_row", lambda raw: (calls.append(1), real(raw))[1])
    return calls


def test_fresh_sessions_cost_one_parse_each(history_dir, monkeypatch):
    now = time.time()
    for i in range(40):
        _write(history_dir, f"s{i}", [_rec(now - 60, seq=n + 1) for n in range(200)])
    calls = _count_parses(monkeypatch)
    stats = store.cleanup_expired(now=now, pause=0)
    assert stats == {"sessions": 40, "rewritten": 0, "removed_sessions": 0, "removed_records": 0}
    assert len(calls) == 40  # the oldest row of each file, not all 8,000
    # Settled sessions are not opened again while their oldest row is in the window.
    del calls[:]
    assert store.cleanup_expired(now=now + DAY, pause=0)["sessions"] == 40
    assert calls == []
    (history_dir / C.PRUNE_INDEX_FILE).write_text("not json")
    assert store.cleanup_expired(now=now + DAY, pause=0)["sessions"] == 40
    assert len(calls) == 40


def test_a_settled_session_is_read_again_once_its_oldest_row_expires(history_dir, monkeypatch):
    now = time.time()
    d = _write(history_dir, "s", [_rec(now - 60, seq=1, script="0001_x.py"), _rec(now - 50, seq=2)])
    (d / "scripts/0001_x.py").write_text("old")
    assert store.cleanup_expired(now=now, pause=0)["removed_records"] == 0
    with open(d / "operations.jsonl", "a") as f:
        f.write(json.dumps(_rec(now + 20 * DAY, seq=3)) + "\n")
    stats = store.cleanup_expired(now=now + 20 * DAY + 5, pause=0)
    assert stats["removed_records"] == 2 and stats["rewritten"] == 1
    assert [r["seq"] for r in _rows(d)] == [3]
    assert not (d / "scripts/0001_x.py").exists()


def test_leading_undo_rows_are_read_only_up_to_the_first_real_row(history_dir, monkeypatch):
    now = time.time()
    rows = [_rec(now - 60, category=C.CAT_UNDO, seq=n + 1) for n in range(3)]
    rows += [_rec(now - 50, seq=n + 4) for n in range(100)]
    _write(history_dir, "s", rows)
    calls = _count_parses(monkeypatch)
    assert store.cleanup_expired(now=now, pause=0)["rewritten"] == 0
    assert len(calls) == 4


def test_expired_rows_and_their_scripts_still_go(history_dir):
    now = time.time()
    old = now - (C.CLEANUP_MAX_AGE_DAYS + 1) * DAY
    d = _write(history_dir, "mixed", [_rec(old, seq=1, script="0001_x.py"), _rec(old + 5, seq=2),
                                      _rec(now - 10, seq=3, script="0003_x.py")])
    (d / "scripts/0001_x.py").write_text("old")
    (d / "scripts/0003_x.py").write_text("new")
    gone = _write(history_dir, "gone", [_rec(old, seq=1)])
    stats = store.cleanup_expired(now=now, pause=0)
    assert stats == {"sessions": 2, "rewritten": 1, "removed_sessions": 1, "removed_records": 3}
    assert [r["seq"] for r in _rows(d)] == [3]
    assert not (d / "scripts/0001_x.py").exists() and (d / "scripts/0003_x.py").exists()
    assert not gone.exists()
    assert not (d / "operations.jsonl.tmp").exists()


def test_undo_only_sessions_follow_their_own_age(history_dir):
    now = time.time()
    stale = now - 2 * DAY
    _write(history_dir, "leak", [_rec(stale, category=C.CAT_UNDO), _rec(stale + 1, category=C.CAT_UNDO, seq=2)])
    recent = _write(history_dir, "recent", [_rec(now - 3600, category=C.CAT_UNDO)])
    before = os.stat(recent / "operations.jsonl").st_mtime_ns
    stats = store.cleanup_expired(now=now, pause=0)
    assert stats["removed_sessions"] == 1 and stats["removed_records"] == 2
    assert sorted(p.name for p in history_dir.iterdir() if p.is_dir()) == ["recent"]
    assert os.stat(recent / "operations.jsonl").st_mtime_ns == before
    assert not (recent / "operations.jsonl.tmp").exists()


def test_torn_and_foreign_lines_are_kept_and_never_hide_a_prune(history_dir):
    now = time.time()
    old = now - (C.CLEANUP_MAX_AGE_DAYS + 1) * DAY
    torn_first = _write(history_dir, "torn_first", ['{"category": "OBJ', _rec(old, seq=1), _rec(now - 5, seq=2)])
    torn_mid = _write(history_dir, "torn_mid", [_rec(old, seq=1), "[1, 2]", "not json", _rec(now - 5, seq=4)])
    only_torn = _write(history_dir, "only_torn", ["{broken"])
    stats = store.cleanup_expired(now=now, pause=0)
    assert stats["rewritten"] == 2 and stats["removed_records"] == 2
    assert (torn_first / "operations.jsonl").read_text().splitlines()[0] == '{"category": "OBJ'
    assert (torn_mid / "operations.jsonl").read_text().splitlines()[:2] == ["[1, 2]", "not json"]
    assert (only_torn / "operations.jsonl").read_text() == "{broken\n"


def test_out_of_order_timestamps_drop_nothing_early(history_dir):
    now = time.time()
    old = now - (C.CLEANUP_MAX_AGE_DAYS + 1) * DAY
    # A fresh first row hides the old one behind it until that first row expires too.
    d = _write(history_dir, "skewed", [_rec(now - 10, seq=1), _rec(old, seq=2), _rec(now - 5, seq=3)])
    assert store.cleanup_expired(now=now, pause=0)["removed_records"] == 0
    assert [r["seq"] for r in _rows(d)] == [1, 2, 3]
    later = now + C.CLEANUP_MAX_AGE_DAYS * DAY - 7
    assert store.cleanup_expired(now=later, pause=0)["removed_records"] == 2
    assert [r["seq"] for r in _rows(d)] == [3]


def test_prune_runs_once_a_day_across_launches(history_dir, monkeypatch):
    runs = []
    real_sweep = store._sweep

    def observed(*args):
        runs.append(1)
        return real_sweep(*args)

    monkeypatch.setattr(store, "_sweep", observed)

    def launch_and_append(label):
        store.reset_cache()  # a new process remembers nothing
        store.append_operation(build_manual_record(scene_delta=None, label=label, category="OBJECT", session_id="s1"))
        if store._cleanup_thread is not None:
            store._cleanup_thread.join(5)

    launch_and_append("first launch")
    assert runs == [1]
    launch_and_append("second launch, same day")
    assert runs == [1]
    real_time = time.time
    monkeypatch.setattr(store.time, "time", lambda: real_time() + DAY)
    launch_and_append("next day")
    assert runs == [1, 1]


def test_unfinished_prune_runs_again(history_dir, monkeypatch):
    real = store._sweep

    def cut_short(*args):
        raise RuntimeError("stopped")

    monkeypatch.setattr(store, "_sweep", cut_short)
    store.append_operation(build_manual_record(scene_delta=None, label="a", category="OBJECT", session_id="s1"))
    store._cleanup_thread.join(5)
    assert not os.path.exists(store._prune_marker())
    runs = []
    monkeypatch.setattr(store, "_sweep", lambda *args: (runs.append(1), real(*args))[1])
    store.reset_cache()
    store.append_operation(build_manual_record(scene_delta=None, label="b", category="OBJECT", session_id="s1"))
    store._cleanup_thread.join(5)
    assert runs == [1] and os.path.isfile(store._prune_marker())


def test_append_racing_a_rewrite_is_not_lost(history_dir, monkeypatch):
    now = time.time()
    old = now - (C.CLEANUP_MAX_AGE_DAYS + 1) * DAY
    d = _write(history_dir, "s1", [_rec(old, seq=1), _rec(now - 5, seq=2)])
    monkeypatch.setattr(store, "_schedule_cleanup_once_per_day", lambda: None)
    in_rewrite, appended = threading.Event(), threading.Event()
    real_replace = os.replace

    def slow_replace(src, dst):
        in_rewrite.set()
        assert not appended.wait(0.3)  # the append must wait for the store lock
        real_replace(src, dst)

    monkeypatch.setattr(store.os, "replace", slow_replace)

    def append():
        in_rewrite.wait(5)
        store.append_operation(build_manual_record(scene_delta=None, label="late", category="OBJECT", session_id="s1"))
        appended.set()

    worker = threading.Thread(target=append)
    worker.start()
    assert store.cleanup_expired(now=now, pause=0)["removed_records"] == 1
    worker.join(5)
    rows = _rows(d)
    assert [r["seq"] for r in rows] == [2, 3] and rows[-1]["label"] == "late"


def test_sessions_are_read_without_the_store_lock(history_dir, monkeypatch):
    now = time.time()
    _write(history_dir, "real", [_rec(now - 60, seq=1)])
    _write(history_dir, "undo", [_rec(now - 60, category=C.CAT_UNDO, seq=n + 1) for n in range(5)])
    held = []
    real = prune_scan.parse_row
    monkeypatch.setattr(prune_scan, "parse_row", lambda raw: (held.append(store._lock.locked()), real(raw))[1])
    assert store.cleanup_expired(now=now, pause=0)["sessions"] == 2
    assert held == [False] * 6


def test_a_long_run_of_undo_rows_is_read_in_slices(history_dir, monkeypatch):
    now = time.time()
    rows = C.PRUNE_ROWS_PER_PAUSE * 3 + 1
    d = _write(history_dir, "undo", [_rec(now - 60, category=C.CAT_UNDO, seq=n + 1) for n in range(rows)])
    naps = []
    monkeypatch.setattr(prune_scan.time, "sleep", naps.append)
    assert store.cleanup_expired(now=now, pause=0.25)["removed_sessions"] == 0
    assert naps == [0.25] * 4  # three inside the file, one after the session
    assert len(_rows(d)) == rows


def test_prune_cannot_unlink_a_recreated_script(history_dir, monkeypatch):
    from mixar.modules.operation_history.core.record import build_agent_record

    d = _write(history_dir, "s", [_rec(1, script="0001_x.py")])
    script = d / "scripts/0001_x.py"
    script.write_text("old")
    monkeypatch.setattr(store, "_schedule_cleanup_once_per_day", lambda: None)
    remove = os.remove

    def recreate():
        rec = build_agent_record(tool_name="x", session_id="s", result_dict={})
        store.append_operation(rec, "new")

    def interleave(path, *args, **kwargs):
        if path == str(script) and not d.exists() and not store._lock.locked():
            recreate()
        return remove(path, *args, **kwargs)

    monkeypatch.setattr(os, "remove", interleave)
    assert store.cleanup_expired()["removed_sessions"] == 1
    if not d.exists():
        recreate()
    assert store.read_script("s", seq=1) == "new"


@pytest.mark.parametrize("restore", ["replace", "shrink", "same_size"])
def test_settled_file_must_still_match(history_dir, restore):
    now = time.time()
    d = _write(history_dir, "s", [_rec(now)])
    path = d / C.OPERATIONS_FILE
    store.cleanup_expired(now=now)
    data = json.dumps(_rec(now - 2 * DAY, C.CAT_UNDO)).encode()
    if restore == "replace":
        other = history_dir / "restored"
        other.write_bytes(data + b" " * 50 + b"\n")
        os.replace(other, path)
    elif restore == "shrink":
        path.write_bytes(data + b"\n")
    else:
        size = path.stat().st_size
        path.write_bytes(data.ljust(size - 1) + b"\n")
        os.utime(path, (now - DAY, now - DAY))
    assert store.cleanup_expired(now=now)["removed_sessions"] == 1


@pytest.mark.parametrize("failure", ["replace", "rmtree", "script"])
def test_failed_changes_are_retried(history_dir, monkeypatch, failure):
    rows = [_rec(1, script="0001_x.py")]
    if failure != "rmtree":
        rows.append(_rec(time.time(), seq=2))
    d = _write(history_dir, "s", rows)
    script = d / "scripts/0001_x.py"
    script.write_text("old")
    marker = history_dir / C.PRUNE_MARKER_FILE
    remove = os.remove
    replace = os.replace

    def busy_log(src, dst):
        if dst == str(d / C.OPERATIONS_FILE):
            denied()
        return replace(src, dst)

    def denied(*args, **kwargs):
        raise PermissionError("busy")

    def busy_script(path, *args, **kwargs):
        if os.fspath(path) == str(script):
            denied()
        return remove(path, *args, **kwargs)

    def busy_tree(*args, **kwargs):
        if not kwargs.get("ignore_errors"):
            denied()

    import shutil
    with monkeypatch.context() as patch:
        if failure == "replace":
            patch.setattr(os, "replace", busy_log)
        elif failure == "rmtree":
            patch.setattr(shutil, "rmtree", busy_tree)
        else:
            patch.setattr(os, "remove", busy_script)
        stats = store.cleanup_expired()
        store._prune_and_mark(int(time.time() // DAY))
        assert stats["removed_records"] == len(rows) - len(_rows(d))
        assert stats["removed_sessions"] == 0
        assert not marker.exists()
        assert script.exists()
    store.reset_cache()
    store._prune_and_mark(int(time.time() // DAY))
    assert marker.exists() and not script.exists()


def test_worker_keeps_its_scheduled_store(history_dir, monkeypatch):
    _write(history_dir, "s", [_rec(time.time())])
    other = history_dir / "other"
    other.mkdir()
    paused, resume = threading.Event(), threading.Event()

    def switch_point(seconds):
        paused.set()
        resume.wait(5)

    monkeypatch.setattr(time, "sleep", switch_point)
    monkeypatch.setattr(store, "PRUNE_PAUSE_SECONDS", 0.001)
    store._schedule_cleanup_once_per_day()
    try:
        assert paused.wait(5)
        monkeypatch.setenv(C.ENV_BASE_DIR, str(other))
        store.reset_cache()
    finally:
        resume.set()
        store._cleanup_thread.join(5)
    assert list(other.iterdir()) == []
    assert (history_dir / C.PRUNE_INDEX_FILE).is_file()
    assert (history_dir / C.PRUNE_MARKER_FILE).is_file()


@pytest.mark.parametrize("foreign", [b"  [1, 2] ", b'{"torn":"\xff'])
def test_unrecognized_rows_prevent_undo_only_deletion(history_dir, foreign):
    now = time.time()
    d = _write(history_dir, "s", [_rec(now - 2 * DAY, C.CAT_UNDO)])
    path = d / C.OPERATIONS_FILE
    path.write_bytes(path.read_bytes() + foreign)
    assert store.cleanup_expired(now=now)["removed_sessions"] == 0
    assert store.cleanup_expired(now=now + 20 * DAY)["rewritten"] == 1
    assert path.read_bytes() == foreign


def test_disposable_sessions_need_no_replacement(history_dir, monkeypatch):
    import builtins
    import errno

    now = time.time()
    _write(history_dir, "undo", [_rec(now - 2 * DAY, C.CAT_UNDO)] * 100)
    _write(history_dir, "expired", [_rec(1)])
    attempts = []
    real_open, real_os_open = open, os.open

    def reject(path):
        if os.path.dirname(os.fspath(path)) in {str(history_dir / "undo"), str(history_dir / "expired")}:
            attempts.append(path)
            raise OSError(errno.ENOSPC, "full")

    def checked_open(path, mode="r", *args, **kwargs):
        if "w" in mode or "x" in mode:
            reject(path)
        return real_open(path, mode, *args, **kwargs)

    def checked_os_open(path, flags, *args, **kwargs):
        if flags & os.O_CREAT:
            reject(path)
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", checked_open)
    monkeypatch.setattr(os, "open", checked_os_open)
    assert store.cleanup_expired(now=now)["removed_sessions"] == 2
    assert not attempts


def test_nonpositive_cutoff_with_empty_index(history_dir):
    _write(history_dir, "s", [_rec(1)])
    assert store.cleanup_expired(now=10)["sessions"] == 1


@pytest.mark.parametrize("sid", [C.PRUNE_INDEX_FILE, C.PRUNE_MARKER_FILE, C.PRUNE_LOCK_FILE, C.WRITE_LOCK_FILE])
def test_metadata_names_are_not_session_names(history_dir, sid):
    for name in (C.PRUNE_INDEX_FILE, C.PRUNE_MARKER_FILE, C.PRUNE_LOCK_FILE, C.WRITE_LOCK_FILE):
        (history_dir / name).write_text(str(int(time.time() // DAY)))
    store.record_operation(sid, "kept")
    assert [row["label"] for row in store.read_operations(sid)] == ["kept"]


def test_settled_append_needs_no_read_or_pause(history_dir, monkeypatch):
    d = _write(history_dir, "s", [_rec(time.time())])
    store.cleanup_expired()
    with (d / C.OPERATIONS_FILE).open("a") as f:
        f.write(json.dumps(_rec(time.time(), seq=2)) + "\n")
    calls = _count_parses(monkeypatch)
    naps = []
    monkeypatch.setattr(time, "sleep", naps.append)
    assert store.cleanup_expired(pause=0.001)["sessions"] == 1
    assert calls == naps == []


def test_partial_directory_failure_retries_only_the_remnant(history_dir, monkeypatch):
    import shutil

    d = _write(history_dir, "s", [_rec(1, script="0001_x.py")])
    (d / "scripts/0001_x.py").write_text("old")
    day = int(time.time() // DAY)

    def partial(folder):
        os.remove(os.path.join(folder, C.OPERATIONS_FILE))
        raise PermissionError("busy")

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", partial)
        store._prune_and_mark(day)
    assert not store._pruned_today(day)
    monkeypatch.setattr(store, "_schedule_cleanup_once_per_day", lambda: None)
    store.record_operation("s", "new")
    store._prune_and_mark(day)
    assert store._pruned_today(day)
    assert [r["label"] for r in store.read_operations("s")] == ["new"]
    assert not list(history_dir.rglob("0001_x.py"))
