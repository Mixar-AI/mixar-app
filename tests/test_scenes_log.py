# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

import json
import os
import sys

import pytest


_SRC_SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src", "scripts"))
if _SRC_SCRIPTS not in sys.path:
    sys.path.insert(0, _SRC_SCRIPTS)


@pytest.fixture
def scenes_log():
    from mixar.modules.common import scenes_log as module  # noqa: PLC0415
    return module


class _Scene:
    def __init__(self, name, sid):
        self.name = name
        self.mixie_session_id = sid


def test_slog_writes_client_record_under_session(tmp_path, monkeypatch, scenes_log):
    monkeypatch.setenv("MIXAR_SCENES_DOSSIER_DIR", str(tmp_path))
    scenes_log.slog("route.pin", _Scene("Kitchen", "sess-a"), target="Kitchen", was="Scene")
    scenes_log._pending.join()
    rows = [json.loads(l) for l in (tmp_path / "sess-a" / "events.jsonl").read_text().splitlines()]
    assert rows == [dict(rows[0], **{"side": "client", "event": "route.pin",
                                     "session_id": "sess-a", "scene": "Kitchen",
                                     "target": "Kitchen", "was": "Scene"})]


def test_slog_unrouted_and_disabled(tmp_path, monkeypatch, scenes_log):
    monkeypatch.setenv("MIXAR_SCENES_DOSSIER_DIR", str(tmp_path))
    scenes_log.slog("route.reject", None, key="agent:x")
    scenes_log._pending.join()
    assert (tmp_path / "_unrouted" / "events.jsonl").exists()
    monkeypatch.setenv("MIXAR_SCENES_DOSSIER_DIR", "0")
    scenes_log.slog("route.reject", _Scene("S", "sess-b"))
    scenes_log._pending.join()
    assert not (tmp_path / "sess-b").exists()


def test_slog_never_raises(tmp_path, monkeypatch, scenes_log):
    bad = tmp_path / "file"
    bad.write_text("x")
    monkeypatch.setenv("MIXAR_SCENES_DOSSIER_DIR", str(bad))
    scenes_log.slog("sweep.lane", _Scene("L", "../escape"), parent="sess-a")


@pytest.mark.parametrize("sid", ["D:x", "D:..", "c:agentlane", "/etc/x", "..", "..."])
def test_slog_files_path_shaped_ids_as_unrouted(tmp_path, monkeypatch, scenes_log, sid):
    """A session id is saved in the .blend, so a crafted file controls it: a
    Windows drive ("D:x"), an absolute path or dots alone never leave the
    dossier root."""
    monkeypatch.setenv("MIXAR_SCENES_DOSSIER_DIR", str(tmp_path))
    scenes_log.slog("route.pin", _Scene("S", sid))
    scenes_log._pending.join()
    assert (tmp_path / "_unrouted" / "events.jsonl").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["_unrouted"]


def test_slog_keeps_lane_ids_with_colons(tmp_path, monkeypatch, scenes_log):
    monkeypatch.setenv("MIXAR_SCENES_DOSSIER_DIR", str(tmp_path))
    scenes_log.slog("route.pin", _Scene("S", "agentlane:sess-a:2"))
    scenes_log._pending.join()
    assert (tmp_path / "agentlane:sess-a:2" / "events.jsonl").exists()


def test_blocked_writer_keeps_order_and_snapshots_input(tmp_path, monkeypatch, scenes_log):
    import threading

    monkeypatch.setenv("MIXAR_SCENES_DOSSIER_DIR", str(tmp_path))
    entered, release = threading.Event(), threading.Event()
    append = scenes_log._append_dossier
    threads = []

    def slow(*args):
        threads.append(threading.get_ident())
        entered.set()
        release.wait(3)
        append(*args)

    monkeypatch.setattr(scenes_log, "_append_dossier", slow)
    scene = _Scene("before", "session")
    names = ["one"]
    try:
        scenes_log.slog("first", scene, names=names)
        assert entered.wait(2)
        names.append("two")
        scene.name = "after"
        scenes_log.slog("second", scene, names=names)
        assert not (tmp_path / "session/events.jsonl").exists()
    finally:
        release.set()
        scenes_log._pending.join()
    rows = [json.loads(line) for line in (tmp_path / "session/events.jsonl").read_text().splitlines()]
    assert [(r["event"], r["scene"], r["names"]) for r in rows] == [
        ("first", "before", ["one"]), ("second", "after", ["one", "two"])]
    assert threads == [scenes_log._writer.ident] * 2
    assert threading.get_ident() not in threads


def test_full_queue_drops_diagnostic_without_waiting(monkeypatch, scenes_log):
    import queue
    from unittest.mock import Mock
    put = Mock(side_effect=queue.Full)
    monkeypatch.setattr(scenes_log._pending, "put_nowait", put)
    scenes_log.slog("route.pin", _Scene("S", "full"))
    put.assert_called_once()
