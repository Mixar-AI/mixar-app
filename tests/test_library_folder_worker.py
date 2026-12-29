# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Library tab reads connected folders on a worker, not the main thread.

While My Libraries shows, the folders are checked for changes every two
seconds. A library with one folder per asset has thousands of them, and a
network drive can take seconds to answer; Mixar froze for that long each time.
"""

from concurrent.futures import Future
import os
from types import SimpleNamespace as NS

import pytest

from mixar.modules.agent_bubble.core import library_media


class _Files(list):
    def add(self):
        self.append(NS(library="", path="", name="", kind="", mtime=0, icon_id=0))
        return self[-1]


class _Library:
    """The Library tab's state, with a worker that runs only when told to."""

    def __init__(self, root):
        self.root, self.jobs, self.available = root, [], True
        self.files, self.libraries = _Files(), []
        self.context = NS(
            window_manager=NS(mixar_generations_files=self.files),
            preferences=NS(filepaths=NS(asset_libraries=self.libraries)))

    def connect(self, name, *pictures):
        for picture in pictures:
            path = self.root / name / picture
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
        self.libraries.append(NS(name=name, path=str(self.root / name)))

    def submit(self, target, *args):
        if not self.available:
            return None
        future = Future()
        self.jobs.append((future, target, args))
        return future

    def work(self):
        future, target, args = self.jobs.pop(0)
        future.set_result(target(*args))

    def refresh(self, force=False):
        return library_media.refresh(self.context, force=force)

    def shown(self):
        return [os.path.relpath(item.path, self.root).replace(os.sep, "/") for item in self.files]


@pytest.fixture
def library(tmp_path, monkeypatch):
    library = _Library(tmp_path)
    monkeypatch.setattr(library_media, "submit_refresh", library.submit)
    monkeypatch.setattr(library_media.bpy.path, "abspath", lambda path: path)
    monkeypatch.setattr(library_media, "_icon_id", lambda _path, _kind: 7)
    monkeypatch.setattr(library_media, "_scan_cache", {})
    monkeypatch.setattr(library_media, "_check", None)
    monkeypatch.setattr(library_media, "_last_refresh", float("-inf"))
    return library


def _wait_interval(monkeypatch):
    monkeypatch.setattr(library_media, "REFRESH_INTERVAL", 0.0)


def test_the_disk_is_read_only_by_the_worker(library, monkeypatch):
    library.connect("Mine", "a.png", "sub/b.mp4")
    touched = []
    for module, name in ((os, "scandir"), (os, "stat"), (os.path, "isdir")):
        real = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *args, _real=real, _name=name, **kwargs:
                            touched.append(_name) or _real(*args, **kwargs))

    library.refresh(force=True)
    assert touched == [] and library.shown() == []
    library.work()
    assert touched
    touched.clear()
    assert library.refresh() is True
    assert touched == []
    assert library.shown() == ["Mine/a.png", "Mine/sub/b.mp4"]


def test_every_folder_of_a_large_flat_library_is_listed(library, monkeypatch):
    monkeypatch.setattr(library_media, "MAX_DIRS", 5)
    pictures = [f"asset_{index:02d}/preview.png" for index in range(20)]
    library.connect("Mine", *pictures)
    library.refresh()
    library.work()
    library.refresh()
    assert library.shown() == [f"Mine/{picture}" for picture in pictures]


def test_one_check_runs_at_a_time(library, monkeypatch):
    _wait_interval(monkeypatch)
    library.connect("Mine", "a.png")
    for _ in range(3):
        library.refresh()
    library.refresh(force=True)
    assert len(library.jobs) == 1


def test_a_library_connected_during_a_check_is_read_right_after_it(library):
    library.connect("First", "a.png")
    library.refresh()
    library.connect("Second", "b.png")
    library.refresh(force=True)
    library.work()
    library.refresh()                       # shows the first, starts the next check
    library.work()
    library.refresh()
    assert library.shown() == ["First/a.png", "Second/b.png"]


def test_a_removed_library_disappears_at_once(library):
    library.connect("First", "a.png")
    library.connect("Second", "b.png")
    library.refresh()
    library.work()
    library.refresh()
    del library.libraries[0]
    assert library.refresh(force=True) is True
    assert library.shown() == ["Second/b.png"]


def test_a_new_picture_and_a_folder_that_went_away_are_noticed(library, monkeypatch):
    _wait_interval(monkeypatch)
    library.connect("Mine", "a.png")
    library.refresh()
    library.work()
    library.refresh()
    (library.root / "Mine/b.png").write_bytes(b"x")
    os.utime(library.root / "Mine", (1, 1))
    library.work()
    library.refresh()
    assert library.shown() == ["Mine/a.png", "Mine/b.png"]
    (library.root / "Mine").rename(library.root / "Elsewhere")
    library.work()
    library.refresh()
    assert library.shown() == []


def test_an_unchanged_library_is_not_listed_again(library, monkeypatch):
    _wait_interval(monkeypatch)
    library.connect("Mine", "a.png")
    library.refresh()
    library.work()
    assert library.refresh() is True
    row = library.files[0]
    library.work()
    assert library.refresh() is False
    assert library.files[0] is row


def test_a_check_is_tried_again_when_no_worker_was_free(library):
    library.connect("Mine", "a.png")
    library.available = False
    library.refresh()
    library.available = True
    library.refresh()
    library.work()
    library.refresh()
    assert library.shown() == ["Mine/a.png"]


def test_a_check_that_fails_keeps_the_list(library, monkeypatch):
    _wait_interval(monkeypatch)
    library.connect("Mine", "a.png")
    library.refresh()
    library.work()
    library.refresh()
    library.jobs.pop(0)[0].set_exception(RuntimeError("worker"))
    library.refresh()
    assert library.shown() == ["Mine/a.png"] and len(library.jobs) == 1
