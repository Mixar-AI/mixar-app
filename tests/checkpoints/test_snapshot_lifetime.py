# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the real queue, file worker, journal and checkpoint index."""

from pathlib import Path
import sys
import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from test_async_snapshots import running
from test_checkpoint_admission import ready, held, Rows


def _settle(r):
    r.q._pool.submit(lambda: None).result(timeout=3)


@pytest.mark.parametrize("phase", ["native", "file", "manifest", "sync"])
@pytest.mark.parametrize("action", ["save", "load"])
def test_stale_point_cleanup(tc, running, phase, action, monkeypatch):
    r = running
    assert r.q.schedule(["first"])
    r.q.drain()
    previous = Path(r.jr.data["save_points"][0]["file"])
    assert r.q.schedule(["second"])
    r.wm.land(2)
    entry = r.q._queue[0]
    if phase == "file":
        release = threading.Event()
        move = r.store.move_file

        def delayed_move(*args):
            assert release.wait(3)
            move(*args)

        monkeypatch.setattr(r.store, "move_file", delayed_move)
        try:
            r.q._pump()
            assert entry.phase == "file"
        finally:
            release.set()
        entry.future.result(timeout=3)
    else:
        while entry.phase != phase:
            r.q._pump()
            entry.future.result(timeout=3)
    unrelated = Path(r.jr.dir, "other.part")
    unrelated.touch()
    if action == "save":
        r.rt._on_save_post(tc.bpy.data.filepath)
    else:
        r.rt._on_load_post()
    r.q.drain()
    _settle(r)
    r.jr._cleanup.submit(lambda: None).result(timeout=3)
    assert unrelated.exists() and not previous.exists()
    assert not Path(entry.staging).exists()
    assert not list(Path(r.jr.dir).glob("sp-*.mixar"))
    assert not list(Path(r.jr.dir).glob("*.tmp"))


@pytest.mark.parametrize("moved", [True, False])
def test_discard_respects_durable_manifest(running, moved):
    r = running
    assert r.q.schedule(["edit"])
    r.wm.land(1)
    job = r.q._queue[0]
    if moved:
        while job.phase != "manifest":
            r.q._pump()
            job.future.result(timeout=3)
    path = job.point["file"] if moved else job.staging
    r.jr.add_snapshot(path, now=job.captured, original_path="")
    r.q.invalidate()
    r.q.drain()
    _settle(r)
    assert Path(path).exists()


def test_published_point_survives_epoch_during_directory_sync(running):
    r = running
    assert r.q.schedule(["edit"])
    r.wm.land(1)
    job = r.q._queue[0]
    while job.phase != "sync":
        r.q._pump()
        job.future.result(timeout=3)
    r.q.invalidate()
    r.q.drain()
    _settle(r)
    assert Path(r.store.read_manifest(r.jr.dir)["save_points"][0]["file"]).exists()


def test_exit_cancels_stale_native_point_but_drains_turn(tc, running):
    r = running
    assert r.q.schedule(["edit"])
    r.q.invalidate()
    turn = tc.m.capture(r.scene, "accepted")
    r.q._exit()
    assert 1 not in r.wm.results
    assert r.wm.finished == [(1, False), (2, False)]
    assert Path(tc.m._file_path(turn)).is_file()


def test_timer_restarts_with_nonempty_queue(tc, running):
    r = running
    assert r.q.schedule(["edit"])
    timers = tc.bpy.app.timers
    timers.register.reset_mock()
    timers.is_registered.side_effect = lambda fn: timers.register.called
    r.rt._tick()
    timers.register.assert_called_once_with(r.q._pump, first_interval=0.05, persistent=True)
    assert len(r.wm.captured) == 1


def test_telemetry_failure_cannot_strand_next_job(tc, running, monkeypatch):
    r = running
    assert r.q.schedule(["edit"])
    r.wm.results[1] = -1
    monkeypatch.setattr(r.rt.telemetry, "save_point_write_failed", Mock(side_effect=[RuntimeError, None]))
    turn = tc.m.capture(r.scene, "next")
    r.q._pump()
    r.q.drain()
    assert Path(tc.m._file_path(turn)).exists()


@pytest.mark.parametrize("new_session", [False, True])
def test_refused_send_keeps_reverted_history(tc, ready, monkeypatch, new_session):
    r = ready
    r.wm.busy = False
    tc.m.capture(r.scene, "later")
    r.q.drain()
    tc.document["bytes"] = b"tip"
    tc.m.capture(r.scene, "tip", kind="tip")
    before = tc.m.list_checkpoints("sess-1")
    assert {row["kind"] for row in before} == {"tip", "turn"}
    if new_session:
        r.scene.mixie_session_id = ""
        r.scene.mixie_checkpoint_session_id = "sess-1"
    r.wm.busy = True
    r.wm.captured.clear()
    r.wm.results.clear()
    held.__wrapped__(r)
    core = r.admission.__package__ + "."
    monkeypatch.setattr(sys.modules[core+"composer_send"], "send_user_message",
                        lambda *_: (False, "model pending"))
    monkeypatch.setitem(sys.modules, core+"queue_processor", NS(get_event_processor=lambda: NS(
        _clear_loader_bubbles=lambda s: s.mixie_chat_messages.pop())))
    r.wm.busy = False
    tc.document["bytes"] = b"refused"
    r.admission._retry()
    r.wm.land(1)
    r.q.drain()
    _settle(r)
    assert tc.m.checkpoint_session_id(r.scene) == "sess-1"
    assert tc.m.list_checkpoints("sess-1") == before
    assert not r.wm.captured[-1][0].exists()
    assert all(Path(tc.m._file_path(row)).exists() for row in before)


def test_held_context_excludes_late_or_removed_chips(tc, ready, monkeypatch):
    from mixar.modules.context_folder.core import attach, grants, files
    from mixar.modules.context_folder.core.registry import FolderRegistry, set_registry_for_tests

    r = ready
    root = Path(r.jr.dir)
    registry = FolderRegistry(root / "registry.json")
    set_registry_for_tests(registry)
    try:
        scene = r.scene
        scene.mixie_context_folders = Rows()
        scene.mixie_context_files = Rows()
        scene.mixie_context_files_id = ""
        for name in ("keep", "removed", "later"):
            (root / name).mkdir()
            (root / name / "brief.txt").write_text(name)
        def add(name):
            attach.attach_folder(scene, str(root / name))
            files.attach_file(scene, str(root / name / "brief.txt"))
        add("keep")
        add("removed")
        held.__wrapped__(r)
        attach.detach_folder(scene, scene.mixie_context_folders[1].folder_id)
        files.detach_file(scene, scene.mixie_context_files[1].file_id)
        add("later")
        contexts = []
        def dispatch(scene, payload):
            selection = getattr(payload, "context_selection", None)
            target = attach.selected_context(scene, selection) if selection is not None else scene
            contexts.append(attach.folder_context_for_send(target, "sess-1"))
            return r.dispatch(scene, payload)
        monkeypatch.setattr(sys.modules[r.admission.__package__+".composer_send"], "send_user_message", dispatch)
        r.wm.busy = False
        r.admission._retry()
        folders = contexts[0]["folders"]
        assert [f["name"] for f in folders] == ["keep", "Attached files"]
        assert [f["path"] for f in folders[-1]["files"]] == ["brief.txt"]
        assert grants.granted("sess-1") == {scene.mixie_context_folders[0].folder_id, scene.mixie_context_files_id}
        assert set(registry.resolve(scene.mixie_context_files_id).files) == {"brief.txt"}
        assert len(scene.mixie_context_files) == len(scene.mixie_context_folders) == 2
    finally:
        grants.clear()
        set_registry_for_tests(None)
