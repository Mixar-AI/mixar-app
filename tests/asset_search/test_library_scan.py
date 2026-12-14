# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

from contextlib import contextmanager
import ntpath
import posixpath
from threading import Event, Thread, get_ident
from types import SimpleNamespace
from unittest.mock import Mock
import weakref

from mixar.modules.asset_search.core import library_scan, preview_worker, scan_worker
from mixar.modules.asset_search.core import train_stream, train_support


def test_scan_keeps_both_asset_types_and_tracks_failed_files(tmp_path):
    folder = tmp_path / "nested"
    folder.mkdir()
    for filename in ("chair.blend", "broken.blend", "ignored.blend1"):
        (folder / filename).touch()

    @contextmanager
    def load(path, *, assets_only):
        assert assets_only and path.endswith(".blend")
        if "broken.blend" in path:
            raise ValueError("broken file")
        yield SimpleNamespace(objects=["Seat"], collections=["Furniture"]), None

    items, failures = scan_worker.discover([("Home", str(tmp_path))], load)
    assert [i["kind"] for i in items] == ["OBJECT", "COLLECTION"]
    assert items[0]["rel_path"] == str((folder / "chair.blend").relative_to(tmp_path))
    assert len(failures) == 1 and "broken.blend" in failures[0][0]


def test_scan_preserves_platform_glob_rules_and_original_names(tmp_path, monkeypatch):
    for filename in ("chair.blend", "Table.BLEND", "Sofa.Blend", "backup.blend1"):
        (tmp_path / filename).touch()

    @contextmanager
    def load(path, *, assets_only):
        yield SimpleNamespace(objects=["Asset"], collections=[]), None

    for platform, expected in (
        (ntpath, {"chair.blend", "Table.BLEND", "Sofa.Blend"}),
        (posixpath, {"chair.blend"}),
    ):
        monkeypatch.setattr(scan_worker, "normcase", platform.normcase)
        items, failures = scan_worker.discover([("Home", str(tmp_path))], load)
        assert not failures
        assert {item["rel_path"] for item in items} == expected


def test_offline_volume_is_not_an_empty_library(tmp_path):
    items, failures = scan_worker.discover([("Home", str(tmp_path / "missing"))], None)
    assert failures and not items
    assert library_scan.read_plan(None, [], Event()) == ([], [])


def test_scan_returns_before_blocked_reader_and_checks_roots(monkeypatch):
    gate = Event()
    roots = (("Home", "/fixtures"),)
    item = dict(name="Chair", library="Home", rel_path="oak.blend", kind="OBJECT")

    def read(*args):
        assert gate.wait(3)
        return [item], []

    monkeypatch.setattr(library_scan, "read_plan", read)
    monkeypatch.setattr(library_scan, "snapshot", lambda *a, **kw: roots)
    scan = library_scan.Scan("mixar", roots)
    assert not scan.done.is_set()
    gate.set()
    assert scan.done.wait(2)
    assert scan.valid(None)
    assert scan.metadata == [dict(name="Chair", library="Home", blend_file="oak.blend")]
    assert scan.counts == {"Home": 1}
    assert scan.filtered({"Chair|Home|oak.blend"}) == [item]
    assert scan.filtered(set()) == []
    roots = ()
    assert not scan.valid(None)


def test_cleanup_waits_for_all_readers_off_ui_thread(monkeypatch):
    release = Event()
    removed = Event()
    calls = []
    reader = Thread(target=release.wait, args=(3,))
    reader.start()

    def cleanup(directory):
        calls.append((get_ident(), directory, reader.is_alive()))
        removed.set()

    monkeypatch.setattr(preview_worker, "cleanup", cleanup)
    preview_worker.retire(None, "preview", None, reader)
    assert not removed.wait(.05)
    release.set()
    assert removed.wait(2)
    assert calls[0][0] != get_ident()
    assert calls[0][1:] == ("preview", False)


def test_aborted_stream_never_sends_removal_only_request(monkeypatch):
    client = Mock()
    monkeypatch.setattr(train_stream, "train_client", lambda: client)
    stream = train_stream.BatchStream()
    stream.abort()
    owner = train_support.UploadProgress()
    train_stream.post_stream(stream, "incremental", [{"name": "Chair"}], weakref.proxy(owner))
    client.post.assert_not_called()
