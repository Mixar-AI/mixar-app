# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
from threading import Event, get_ident

import pytest

from mixar.modules.session_recovery import journal


@pytest.fixture
def live(tmp_path):
    jr = journal.Journal(str(tmp_path / "recovery"), pid=123, defer_cleanup=True)
    try:
        yield jr
    finally:
        jr.close_clean()


def save(jr, src, content=b"point"):
    src.write_bytes(content)
    return jr.add_save_point(str(src), now=100, cost_s=.01, reason="timer", original_path="")


@pytest.mark.parametrize("action", ["save", "switch"])
def test_pending_deletion_cannot_touch_new_point(live, tmp_path, monkeypatch, action):
    src = tmp_path / "123_autosave.mixar"
    old = save(live, src)
    started, release, finished = Event(), Event(), Event()
    remove = journal._remove
    calls = []

    def delayed(path):
        calls.append((get_ident(), journal.read_manifest(live.dir)["save_points"]))
        started.set()
        release.wait(3)
        remove(path)
        finished.set()

    monkeypatch.setattr(journal, "_remove", delayed)
    try:
        if action == "save":
            live.note_user_save("work.mixar", now=101)
        else:
            live.reset_document("next.mixar")
        assert started.wait(2) and not finished.is_set()
        assert calls[0][0] != get_ident()
        assert calls[0][1] == []
        new = save(live, src, b"new")
        assert old["file"] != new["file"]
    finally:
        release.set()
    assert finished.wait(2)
    assert not Path(old["file"]).exists()
    assert Path(new["file"]).read_bytes() == b"new"
    assert journal.read_manifest(live.dir)["save_points"] == [new]


def test_failed_publication_keeps_all_previous_fallbacks(live, tmp_path, monkeypatch):
    src = tmp_path / "123_autosave.mixar"
    previous = [save(live, src) for _ in range(3)]

    def fail(*args):
        raise OSError("No space left")

    with monkeypatch.context() as patch:
        patch.setattr(journal, "write_manifest", fail)
        with pytest.raises(OSError, match="No space"):
            save(live, src, b"new")
    assert src.read_bytes() == b"new"
    assert live.data["save_points"] == previous
    assert journal.read_manifest(live.dir)["save_points"] == previous
    assert all(Path(point["file"]).exists() for point in previous)
    retry = save(live, src, b"retry")
    assert journal.read_manifest(live.dir)["save_points"] == previous[1:] + [retry]


def test_worker_unavailable_does_not_invalidate_published_save(live, tmp_path, monkeypatch):
    src = tmp_path / "123_autosave.mixar"

    def unavailable(*args):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(live._cleanup, "submit", unavailable)
    points = [save(live, src) for _ in range(4)]
    assert journal.read_manifest(live.dir)["save_points"] == points[1:]
    assert all(Path(point["file"]).exists() for point in points)


@pytest.mark.parametrize("operation", ["fstat", "write"])
def test_windows_lock_setup_failure_closes_descriptor(tmp_path, monkeypatch, operation):
    from unittest.mock import Mock

    windows = Mock()
    windows.name = "nt"
    windows.path = journal.os.path
    windows.O_RDWR, windows.O_CREAT = journal.os.O_RDWR, journal.os.O_CREAT
    windows.open.return_value = 42
    windows.close.return_value = None
    windows.fstat.return_value.st_size = 0
    getattr(windows, operation).side_effect = OSError("lock setup failed")
    monkeypatch.setattr(journal, "os", windows)
    with pytest.raises(OSError, match="lock setup failed"):
        journal.acquire_lock(str(tmp_path))
    windows.close.assert_called_once_with(42)
