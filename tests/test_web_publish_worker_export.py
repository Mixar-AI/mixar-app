# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""The publish export runs in the render worker, never on the app's main thread
(mixar-backend#2375), and its progress shows outside the Export popup."""

import json
import os
from types import SimpleNamespace

import pytest

from mixar.modules.common.notifications.store import get_notification_store
from mixar.modules.common.render_worker import protocol, snapshot, supervisor, worker_jobs
from mixar.modules.web_publish.core import shader_export, toasts, workspace
from mixar.modules.web_publish.core.publish_state import PublishProgress, PublishResult, PublishState


@pytest.fixture
def app(monkeypatch, tmp_path):
    """``start`` with the snapshot, supervisor and timers recorded."""
    import bpy

    calls = SimpleNamespace(released=[], cancelled=[], forgotten=[], outcomes=[], poll=None,
                            message=None, kind="", reply={"state": "running"})
    record = {"folder": str(tmp_path / "snap"), "path": "snap.blend", "images": "images.json"}
    monkeypatch.setattr(snapshot, "write", lambda purpose, background: record)
    monkeypatch.setattr(snapshot, "acquire", lambda r: None)
    monkeypatch.setattr(snapshot, "release", calls.released.append)

    def submit(kind, message, timeout_s, ready):
        calls.kind, calls.message = kind, message
        return "j1"

    monkeypatch.setattr(supervisor, "submit", submit)
    monkeypatch.setattr(supervisor, "poll", lambda job: calls.reply)
    monkeypatch.setattr(supervisor, "cancel", calls.cancelled.append)
    monkeypatch.setattr(supervisor, "forget", calls.forgotten.append)
    monkeypatch.setattr(bpy.app.timers, "register",
                        lambda fn, **kwargs: setattr(calls, "poll", fn))
    calls.state = PublishState()
    calls.state.begin("p1", "Loft", "panel")
    calls.folder = str(tmp_path)

    def start(plans=()):
        shader_export.start(calls.folder, SimpleNamespace(name="Loft"),
                            [SimpleNamespace(name="Chair")], list(plans), True,
                            calls.state, calls.outcomes.append)

    calls.start = start
    return calls


def test_the_export_is_a_worker_job_on_a_snapshot(app):
    app.start()
    assert app.kind == app.message["kind"] == "publish" and "publish" in protocol.JOB_KINDS
    assert app.message["snapshot"] == "snap.blend" and app.message["images"] == "images.json"
    assert app.message["params"]["meshes"] == ["Chair"]
    assert app.poll() == shader_export.POLL_S and app.outcomes == []
    with open(app.message["out"], "w", encoding="utf-8") as handle:
        json.dump({"success": True, "warning": ""}, handle)
    app.reply = {"state": "done"}
    assert app.poll() is None
    assert app.outcomes == [{"result": {"success": True, "warning": ""}}]
    assert len(app.released) == 1 and app.forgotten == ["j1"]


def test_cancel_kills_the_job_and_releases_the_snapshot(app):
    app.start()
    app.state.request_cancel()
    assert app.poll() is None
    assert app.cancelled == ["j1"] and app.outcomes == [{"cancelled": True}]
    assert len(app.released) == 1


@pytest.mark.parametrize("plans, code, expected", [
    ((), "worker_crashed", "Publish failed (worker_crashed)"),
    ((), "worker_timeout", "Publish failed (worker_timeout)"),
    (({"material": "Wood"},), "worker_job_failed",
     "Could not prepare shader textures; publication stopped"),
])
def test_a_failed_worker_says_what_failed(app, plans, code, expected):
    app.start(plans)
    app.reply = {"state": "failed", "error": code}
    app.poll()
    outcome = app.outcomes[0]
    assert outcome["error"].format(**outcome.get("args", {})) == expected


def test_an_export_refusal_reaches_the_user(app):
    app.start()
    with open(app.message["out"], "w", encoding="utf-8") as handle:
        json.dump({"success": False, "error": "Wood: add a UV map"}, handle)
    app.reply = {"state": "done"}
    app.poll()
    assert app.outcomes == [{"error": "{message}", "args": {"message": "Wood: add a UV map"}}]


def test_shader_progress_is_reported_while_the_job_runs(app):
    app.start([{"material": "Wood"}])
    with open(os.path.join(app.folder, "progress.json"), "w", encoding="utf-8") as handle:
        json.dump({"done": 1, "total": 2}, handle)
    app.poll()
    progress, _ = app.state.snapshot()
    assert progress.progress == pytest.approx(0.32) and progress.detail_args == {"done": 1, "total": 2}


def test_the_worker_dispatches_publish_jobs(monkeypatch, tmp_path):
    scene, layer = object(), object()
    monkeypatch.setattr(worker_jobs, "bpy", SimpleNamespace(
        ops=SimpleNamespace(wm=SimpleNamespace(open_mainfile=lambda **kwargs: None))))
    monkeypatch.setattr(worker_jobs, "restore_images", lambda path: None)
    monkeypatch.setattr(worker_jobs, "_context", lambda job: (scene, layer))
    monkeypatch.setattr(shader_export, "run", lambda *args, **kwargs: {"args": args == (scene, layer),
                                                                      **kwargs})
    result = worker_jobs._run_snapshot_job(
        {"kind": "publish", "snapshot": "s", "params": {"folder": "f"}}, 0.0, {})
    assert result == {"args": True, "folder": "f"}


def test_the_workspace_goes_with_the_session_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(supervisor, "root_dir", lambda: str(tmp_path))
    folder, glb = workspace.make_export_workspace()
    assert os.path.dirname(folder) == str(tmp_path) and os.path.dirname(glb) == folder
    workspace.cleanup_workspace(folder)
    assert not os.path.exists(folder)


# -- the toast ------------------------------------------------------------------


@pytest.fixture
def store(monkeypatch):
    from mixar.modules.common.notifications import toast_timer

    monkeypatch.setattr(toast_timer, "ensure_toast_timer_running", lambda: None)
    store = get_notification_store()
    store.reset()
    toasts._last.update(publish="", content=None)
    yield store
    store.reset()


def _toast(store):
    return next((i for i in store.get_visible() if i.id == toasts.TOAST_ID), None)


def test_progress_shows_in_a_toast_with_cancel(store):
    toasts.update("p1", PublishProgress(status="EXPORTING", detail="Exporting scene…"), PublishResult())
    toast = _toast(store)
    assert toast.title == "Exporting scene…" and toast.is_sticky
    assert toast.actions[0].operator == "mixar.web_publish_cancel"
    toasts.update("p1", PublishProgress(status="UPLOADING", progress=0.42), PublishResult())
    assert _toast(store).body == "42%"


def test_a_dismissed_toast_stays_away_until_the_outcome(store):
    toasts.update("p1", PublishProgress(status="EXPORTING"), PublishResult())
    store.dismiss(toasts.TOAST_ID)
    toasts.update("p1", PublishProgress(status="UPLOADING", progress=0.5), PublishResult())
    assert _toast(store) is None
    failed = PublishProgress(status="ERROR", error="Publish failed ({kind})",
                             error_args={"kind": "worker_crashed"})
    toasts.update("p1", failed, PublishResult())
    assert _toast(store).body == "Publish failed (worker_crashed)"
    store.dismiss(toasts.TOAST_ID)
    toasts.update("p1", failed, PublishResult())
    assert _toast(store) is None


def test_cancel_removes_the_toast(store):
    toasts.update("p1", PublishProgress(status="EXPORTING"), PublishResult())
    toasts.update("p1", PublishProgress(status="CANCELLED"), PublishResult())
    assert _toast(store) is None
