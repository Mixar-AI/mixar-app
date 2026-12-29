# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Real publication, scheduler, manifest, and worker. Only native capture is simulated."""

import os
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from helpers import _scene, _send


class Native:
    def __init__(self, document):
        self.document = document
        self.captured = []
        self.results = {}
        self.finished = []
        self.busy = False

    def mixar_snapshot_start(self, staging, *, turn):
        if self.busy:
            return 0
        self.captured.append((Path(staging), self.document["bytes"], turn))
        return len(self.captured)

    def land(self, ticket):
        path, data, _ = self.captured[ticket - 1]
        path.write_bytes(data)
        self.results[ticket] = 1

    def mixar_snapshot_poll(self, ticket, *, wait):
        if wait and ticket not in self.results:
            self.land(ticket)
        return self.results.get(ticket, 0)

    def mixar_snapshot_finish(self, ticket, *, filed):
        self.finished.append((ticket, filed))


@pytest.fixture
def running(tc, tmp_path, monkeypatch):
    tc.bpy.app.handlers.persistent = lambda fn: fn
    from mixar.modules.session_recovery import journal, runtime as rt, snapshots as queue
    from mixar.modules.session_recovery.scheduler import SavePointScheduler

    native = Native(tc.document)
    tc.bpy.context.window_manager = native
    tc.bpy.app.handlers.exit_pre = []
    tc.bpy.app.timers.is_registered.return_value = False
    monkeypatch.setattr(rt, "bpy", tc.bpy)
    jr = journal.Journal(str(tmp_path / "recovery"), pid=1234, defer_cleanup=True)
    scheduler = SavePointScheduler()
    monkeypatch.setitem(rt._state, "journal", jr)
    monkeypatch.setitem(rt._state, "scheduler", scheduler)
    monkeypatch.setattr(rt, "_busy", lambda: False)
    monkeypatch.setattr(rt, "_tab_scenes", lambda: [SimpleNamespace(name="A"), SimpleNamespace(name="B")])
    monkeypatch.setattr(rt, "agent_scenes", lambda: [{"session_id": "two"}])
    monkeypatch.setattr(rt, "_job_records", lambda: [{"backend_job_id": "import"}])
    monkeypatch.setattr(rt.telemetry, "track", lambda *a, **kw: None)
    assert not queue._queue
    try:
        yield SimpleNamespace(q=queue, wm=native, jr=jr, scheduler=scheduler, rt=rt,
                              scene=_scene(), store=journal)
    finally:
        queue.drain()
        queue._pool.submit(lambda: None).result()
        jr.close_clean()


def test_send_does_not_write_hash_or_wait_and_two_sends_publish_in_order(tc, running, monkeypatch):
    r = running
    hashes = []
    original = tc.m.checkpoint_store._sha256

    def digest(path):
        hashes.append(threading.get_ident())
        return original(path)

    monkeypatch.setattr(tc.m.checkpoint_store, "_sha256", digest)
    first = tc.m.capture(r.scene, "first")
    tc.m.bind_request(first, "req1")
    _send(r.scene)
    tc.document["bytes"] = b"changed"
    second = tc.m.capture(r.scene, "second")
    tc.m.bind_request(second, "req2")
    assert first["_pending"] and second["_pending"]
    assert not tc.bpy.ops.wm.save_as_mainfile.called and not hashes
    assert not tc.m.can_restore(r.scene)[0]
    r.wm.land(2)
    assert r.q._pump() and not hashes and not tc.m.list_checkpoints("sess-1")
    r.wm.land(1)
    r.q.drain()
    rows = tc.m.list_checkpoints("sess-1")
    assert [(i["turn_index"], i["request_id"]) for i in rows] == [(3, "req2"), (2, "req1")]
    assert [Path(tc.m._file_path(i)).read_bytes() for i in rows] == [b"changed", b"scene-v1"]
    assert len(hashes) == 2 and threading.get_ident() not in hashes
    assert tc.m.can_restore(r.scene)[0] and "_pending" not in first
    assert r.wm.finished == [(1, False), (2, False)]
    assert not r.jr.data["save_points"]
    for point, item in zip(r.jr.data["snapshots"], reversed(rows), strict=True):
        assert os.path.samefile(point["file"], tc.m._file_path(item))


def test_no_extra_capture_for_pending_point_and_no_lost_requests(tc, running):
    r = running
    r.scheduler.request("edit", 1)
    r.scheduler.note_change()
    tc.m.capture(r.scene, "first")
    for _ in range(30):
        r.rt._tick()
    assert len(r.wm.captured) == 1
    r.scheduler.request("edit", 2)
    r.scheduler.note_change()
    r.q.drain()
    assert r.scheduler.reasons == ["edit"] and r.scheduler.changes == 2
    assert r.jr.data["snapshots"][0]["scenes"] == ["A", "B"]


def test_idle_recovery_busy_then_retry_and_manifest_race(running):
    r = running
    r.wm.busy = True
    r.scheduler.request("turn_end", 1)
    r.rt._tick()
    assert not r.wm.captured and not r.scheduler.last_failed_at
    r.wm.busy = False
    r.rt._tick()
    r.wm.land(1)
    job = r.q._queue[0]
    while job.phase != "manifest":
        r.q._pump()
        job.future.result()
    r.jr.note_job_landed("import", now=job.captured + 1)
    r.q.drain()
    data = r.store.read_manifest(r.jr.dir)
    assert data == r.jr.data and data["landed_jobs"][0]["id"] == "import"
    assert data["save_points"][0]["at"] == job.captured
    assert not r.scheduler.reasons and r.wm.finished == [(1, True)]


@pytest.mark.parametrize("action", ["load", "save"])
def test_stale_capture_stays_in_own_timeline_only(tc, running, action):
    r = running
    tc.m.capture(r.scene, "before switch")
    if action == "load":
        r.rt._on_load_post()
    else:
        r.rt._on_save_post(tc.bpy.data.filepath)
    r.q.drain()
    assert tc.m.list_checkpoints("sess-1")
    assert not r.jr.data["save_points"] and not r.jr.data["snapshots"]
    assert r.wm.finished == [(1, False)]


def test_low_disk_preserves_old_branch_and_recovery(tc, running, monkeypatch):
    r = running
    first = tc.m.capture(r.scene, "old")
    r.q.drain()
    monkeypatch.setattr(tc.m.checkpoint_store, "_write_index",
                        lambda *a: (_ for _ in ()).throw(OSError("full")))
    tc.document["bytes"] = b"new"
    tc.m.capture(r.scene, "replacement branch")
    r.q.drain()
    assert tc.m.list_checkpoints("sess-1") == [first]
    assert Path(tc.m._file_path(first)).read_bytes() == b"scene-v1"
    assert not r.jr.seq and r.wm.finished[-1] == (2, False)
    assert not list(Path(tc.m.session_dir("sess-1")).glob("*.part"))


def test_crash_mid_write_and_native_failure_never_offer_partial(tc, running):
    r = running
    tc.m.capture(r.scene, "missing")
    r.wm.captured[0][0].write_bytes(b"partial")
    assert not tc.m.list_checkpoints("sess-1")
    assert not r.store.read_manifest(r.jr.dir)["save_points"]
    r.wm.results[1] = -1
    r.q.drain()
    assert not tc.m.list_checkpoints("sess-1") and not r.jr.seq
    assert r.wm.finished == [(1, False)]


def test_shutdown_drains_with_late_request_id(tc, running):
    r = running
    record = tc.m.capture(r.scene, "late")
    r.wm.land(1)
    r.q._pump()
    tc.m.bind_request(record, "bound")
    tc.bpy.app.handlers.exit_pre[0](True)
    assert tc.m.list_checkpoints("sess-1")[0]["request_id"] == "bound"
    assert not r.q.pending_turn()


def test_link_unavailable_keeps_independent_points(tc, running, monkeypatch):
    r = running
    monkeypatch.setattr(os, "link", lambda *a: (_ for _ in ()).throw(OSError("EXDEV")))
    record = tc.m.capture(r.scene, "external")
    r.q.drain()
    assert r.jr.data["snapshots"][0]["file"] == tc.m._file_path(record)
    assert r.wm.finished == [(1, False)]


def test_bounded_backlog_does_not_block_or_mislabel_later_state(tc, running):
    r = running
    for _ in range(r.q._MAX_PENDING):
        assert tc.m.capture(r.scene, "turn")
        _send(r.scene)
    assert tc.m.capture(r.scene, "busy") is None
    assert len(r.wm.captured) == r.q._MAX_PENDING
    r.q.drain()
    assert len(tc.m.list_checkpoints("sess-1")) == r.q._MAX_PENDING


def test_overlapping_capture_watermarks_preserve_new_edit(tc, running):
    r = running
    r.scheduler.note_change(10)
    tc.m.capture(r.scene, "first")
    _send(r.scene)
    r.scheduler.note_change(3)
    tc.m.capture(r.scene, "second")
    r.scheduler.note_change(2)
    r.q.drain()
    assert r.scheduler.changes == 15


def test_jump_keeps_durable_copy_or_refuses(tc, running):
    r = running
    saved = tc.m.capture(r.scene, "tip", kind="tip")
    assert Path(tc.m._file_path(saved)).read_bytes() == tc.document["bytes"]
    assert not tc.bpy.ops.wm.save_as_mainfile.called
    r.wm.busy = True
    assert tc.m.capture(r.scene, "safety", kind="safety") is None
    assert tc.m.list_checkpoints("sess-1") == [saved]


def test_manifest_enospc_does_not_retire_previous_or_ack_native(running, monkeypatch):
    r = running
    r.q.schedule(["first"])
    r.q.drain()
    previous = r.store.read_manifest(r.jr.dir)
    monkeypatch.setattr(r.store, "stage_manifest",
                        lambda *a: (_ for _ in ()).throw(OSError("full")))
    r.q.schedule(["next"])
    r.q.drain()
    assert r.store.read_manifest(r.jr.dir) == previous
    assert Path(previous["save_points"][0]["file"]).is_file()
    assert r.wm.finished == [(1, True), (2, False)]


def test_load_after_manifest_staged_cannot_publish_old_bytes(running):
    r = running
    r.q.schedule(["edit"])
    r.wm.land(1)
    entry = r.q._queue[0]
    while entry.phase != "manifest":
        r.q._pump()
        entry.future.result()
    r.rt._on_load_post()
    r.q.drain()
    assert not r.store.read_manifest(r.jr.dir)["save_points"]
    assert r.wm.finished == [(1, False)]


def test_native_fallback_from_previous_document_is_excluded(running):
    from mixar.modules.session_recovery.decision import candidates_for

    jr = running.jr
    jr.reset_document("second.mixar")
    start = jr.data["document_since"]
    autosaves = [{"pid": jr.data["pid"], "path": path, "mtime": start + delta}
                 for path, delta in (("old", -0.25), ("new", 1))]
    assert [c["path"] for c in candidates_for(jr.data, autosaves=autosaves,
                                             exists=lambda _: True)] == ["new"]


def test_first_confirmed_replacement_releases_in_one_manifest_write(running, monkeypatch):
    r = running
    previous = Path(r.jr.root) / "previous"
    previous.mkdir()
    r.jr.set_inherited([{"source_dir": str(previous)}])
    r.jr.set_fields(restore_attempt={"confirmed": False})
    r.q.schedule(["timer"])
    r.q.drain()
    assert previous.exists() and r.jr.data["inherited_points"]
    r.jr.set_fields(restore_attempt={"confirmed": True})
    writes = []
    stage = r.store.stage_manifest

    def spy(*args):
        writes.append(threading.get_ident())
        return stage(*args)

    monkeypatch.setattr(r.store, "stage_manifest", spy)
    r.q.schedule(["after restore"])
    r.q.drain()
    r.jr._cleanup.submit(lambda: None).result()
    assert len(writes) == 1 and threading.get_ident() not in writes
    assert not previous.exists() and not r.store.read_manifest(r.jr.dir)["inherited_points"]


def _live_tab(tc, r):
    tc.bpy.app.handlers.depsgraph_update_post = [r.rt._on_depsgraph_update]
    tc.bpy.app.handlers.load_pre = []
    tc.bpy.data.scenes = [r.scene]
    r.scene.session_uid = 42
    r.scene.frame_current = 1
    r.scene.mixie_chat_mode = "AGENT"
    r.scene.mixie_chat_input = "draft"
    r.scene.mixie_chat_pending_attachments = []
    r.scene.mixie_chat_messages[-1].bubble_id = "previous"
    r.wm.mixie_chat_undo_stamp = "4:0x123:move"
    r.wm.windows = [SimpleNamespace(scene=r.scene)]


@pytest.mark.parametrize("completed", [True, False])
def test_fresh_turn_after_scheduled_point(tc, running, completed):
    r = running
    _live_tab(tc, r)
    r.q.schedule(["agent_script"])
    if completed:
        r.q.drain()
    record = tc.m.capture(r.scene, "turn")
    tc.m.bind_request(record, "next")
    r.q.drain()
    assert len(r.wm.captured) == 2
    assert record["request_id"] == "next"
    assert not os.path.samefile(tc.m._file_path(record), r.jr.data["save_points"][0]["file"])
    assert r.jr.seq == 1


@pytest.mark.parametrize("changed", ["undo", "depsgraph", "script", "chat", "draft", "load"])
def test_change_guards_prevent_coalescing(tc, running, changed):
    r = running
    _live_tab(tc, r)
    r.q.schedule(["timer"])
    if changed == "undo":
        r.wm.mixie_chat_undo_stamp = "4:0x456:move"
    elif changed == "depsgraph":
        r.rt._on_depsgraph_update()
    elif changed == "script":
        r.rt.request_save_point("agent_script")
    elif changed == "chat":
        _send(r.scene)
        r.scene.mixie_chat_messages[-1].bubble_id = "new"
    elif changed == "draft":
        r.scene.mixie_chat_input = "new"
    else:
        r.q.invalidate()
    assert tc.m.capture(r.scene, "turn")
    assert len(r.wm.captured) == 2


@pytest.mark.parametrize("completed", [True, False])
def test_file_switch_cannot_retire_source_of_an_accepted_turn(tc, running, completed):
    r = running
    _live_tab(tc, r)
    r.q.schedule(["timer"])
    if completed:
        r.q.drain()
    receipt = tc.m.capture(r.scene, "before switch")
    r.rt._on_load_post()
    r.jr._cleanup.submit(lambda: None).result()
    r.q.drain()
    assert len(r.wm.captured) == 2
    assert Path(tc.m._file_path(receipt)).read_bytes() == b"scene-v1"
    assert not r.jr.data["save_points"]


def test_direct_save_point_admits_once_without_waiting_or_sync_operator(tc, running):
    r = running
    assert r.rt.write_save_point(["timer"]) is True
    assert not r.rt.write_save_point(["timer"])
    assert len(r.wm.captured) == 1 and not r.wm.results and not r.jr.seq
    assert not tc.bpy.ops.wm.save_auto_save.called
    r.q.drain()
    assert r.jr.data["save_points"][0]["reason"] == "timer"


def test_first_input_sample_cannot_drop_a_direct_recovery_request(tc, running):
    r = running
    r.wm.busy = True
    assert not r.rt.write_save_point(["manual"])
    assert not r.wm.captured and r.scheduler.reasons == ["manual"]
    r.wm.busy = False
    r.scheduler.last_request_at -= 3
    r.rt._tick()
    assert len(r.wm.captured) == 1 and not tc.bpy.ops.wm.save_auto_save.called
    r.q.drain()
    assert not r.scheduler.reasons


def test_recovery_and_turn_stamp_never_enter_an_operator(tc, running, monkeypatch):
    r = running
    _live_tab(tc, r)
    calls = []
    monkeypatch.setattr(r.wm, "mixar_snapshot_stamp",
                        lambda: calls.append(1) or "4:0x123:move", raising=False)
    tc.bpy.ops.mixie_chat.undo_stamp.reset_mock()
    assert r.q.schedule(["timer"])
    assert tc.m.capture(r.scene, "turn")
    r.q.drain()
    assert len(r.wm.captured) == 2 and not calls
    tc.bpy.ops.mixie_chat.undo_stamp.assert_not_called()


@pytest.mark.parametrize("failure", ["stat", "rename", "manifest", "directory"])
def test_publication_failure_keeps_newest_recovery(tc, running, monkeypatch, failure):
    r = running
    r.q.schedule(["first"])
    r.q.drain()
    previous = Path(r.jr.data["save_points"][0]["file"])
    tc.document["bytes"] = b"newest"
    assert r.q.schedule(["second"])
    staging = r.wm.captured[-1][0]
    real = r.store.replace

    def deny(*_):
        raise PermissionError("denied")

    def replace(src, dst):
        if str(dst).endswith("manifest.json"):
            deny()
        real(src, dst)

    if failure == "stat":
        monkeypatch.setattr(os.path, "getsize", deny)
    elif failure == "rename":
        monkeypatch.setattr(r.store, "replace", deny)
    elif failure == "manifest":
        monkeypatch.setattr(r.store, "replace", replace)
    else:
        monkeypatch.setattr(r.store, "sync_directory", deny)
    r.q.drain()
    r.q._pool.submit(lambda: None).result()
    latest = staging if failure in ("stat", "rename") else Path(r.jr.dir) / "sp-2.mixar"
    assert latest.read_bytes() == b"newest" and previous.is_file()
    assert r.wm.finished[-1] == (2, False)
