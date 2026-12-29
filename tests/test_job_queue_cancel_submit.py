# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Cancellation across the upload and submit callbacks."""

from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mixar.modules.common.api import processor
from mixar.modules.common.api.client import HTTPClient
from mixar.modules.common.api.executor import HTTPExecutor
from mixar.modules.common.api.request_queue import RequestQueues
from mixar.modules.common.api.response import APIResponse
from mixar.modules.common.api.services import job_queue_service
from mixar.modules.common.job_queue.core import queue_download, queue_manager
from mixar.modules.common.job_queue.core.generic_jobs import AsyncGLBJob, StreamingVideoJob
from mixar.modules.common.job_queue.core.job import JobState
from mixar.modules.common.job_queue.core.staged_image_job import StagedImageJob


@pytest.fixture
def service(monkeypatch):
    service = Mock(spec=job_queue_service.JobQueueService)
    monkeypatch.setattr(job_queue_service, "get_job_queue_service", lambda: service)
    monkeypatch.setattr(queue_manager, "_queues", {})
    monkeypatch.setattr(queue_manager, "_ensure_sync_watchdog", lambda: None)
    return service


@pytest.mark.parametrize("kind", ["video_gen", "video_upscale", "image_upscale"])
def test_cancel_during_upload_stops_staging_and_submit(service, kind):
    queue = queue_manager.get_queue(kind)
    if kind == "image_upscale":
        job = StagedImageJob(job_type=kind, source_input={"bytes": b"image"})
    elif kind == "video_upscale":
        job = StreamingVideoJob(job_type=kind, video_inputs=[{"filepath": "clip.mp4"}],
                                single_video_key=True, video_key_field="video_s3_key")
    else:
        job = StreamingVideoJob(job_type=kind, image_inputs=[{"bytes": b"a"}, {"bytes": b"b"}])
    assert queue.submit(job)
    uploaded = service.stage_media.call_args.kwargs["on_success"]
    queue.cancel(job.id)
    uploaded(APIResponse(True, 200, {"data": {"s3_key": "key", "duration_seconds": 1}}))

    service.stage_media.assert_called_once()
    service.enqueue.assert_not_called()
    assert job.state == JobState.CANCELLED and not queue.has_active_work()
    assert job.payload == {}


def test_cancel_from_submit_listener_prevents_send(service):
    queue = queue_manager.get_queue("model")
    job = AsyncGLBJob()

    def cancel_on_submit(q):
        if job.state == JobState.RUNNING_SUBMIT:
            q.cancel(job.id)

    queue.add_listener(cancel_on_submit)
    assert queue.submit(job)
    service.enqueue.assert_not_called()
    assert job.state == JobState.CANCELLED


def test_cancel_targets_only_original_submit_once(service):
    queue = queue_manager.get_queue("model")
    job = AsyncGLBJob(label="chair")
    assert queue.submit(job)
    accepted = service.enqueue.call_args.kwargs["on_success"]
    response = APIResponse(True, 202, {"data": {"job_id": "old"}})

    queue.cancel(job.id)
    assert job.state == JobState.CANCELLED and not queue.has_active_work()
    queue.clear_completed()

    retry = AsyncGLBJob(label=job.label)
    assert queue.submit(retry)
    service.enqueue.call_args.kwargs["on_success"](APIResponse(True, 202, {"job_id": "new"}))
    accepted(response)
    accepted(response)  # Idempotent retry of the original request.

    service.cancel_job.assert_called_once_with("old")
    assert job.state == JobState.CANCELLED
    assert retry.state == JobState.RUNNING_POLL and retry.backend_job_id == "new"


@pytest.mark.parametrize("kind", ["submit", "upload"])
def test_cancel_while_waiting_for_http_worker(service, monkeypatch, kind):
    for cls in (HTTPExecutor, RequestQueues, processor.APIQueueProcessor):
        monkeypatch.setattr(cls, "_instance", None)
    monkeypatch.setattr(job_queue_service, "_require_auth", lambda: None)
    client = HTTPClient(base_url="https://example.test")
    client._get_default_headers = lambda: {}
    api = job_queue_service.JobQueueService(client)
    service.enqueue, service.stage_media = api.enqueue, api.stage_media
    client._session.request = Mock()
    release = Event()
    executor = HTTPExecutor()
    executor.start(pool_size=1)
    queue = queue_manager.get_queue("model")
    job = StagedImageJob(source_input={"bytes": b"image"}) if kind == "upload" else AsyncGLBJob()
    requests = RequestQueues()
    try:
        executor._pool.submit(lambda: release.wait(5))
        assert queue.submit(job)
        queue.cancel(job.id)
    finally:
        release.set()
        executor.stop(wait=True)

    processor.APIQueueProcessor()._poll_callback()
    client._session.request.assert_not_called()
    service.cancel_job.assert_not_called()
    assert job.state == JobState.CANCELLED
    assert not requests.callback_count() and not requests.expired_callback_count()


def test_full_sync_leaves_cancelled_job_unchanged(service):
    queue = queue_manager.get_queue("model")
    job = AsyncGLBJob(model="original")
    assert queue.submit(job)
    accepted = service.enqueue.call_args.kwargs["on_success"]
    response = APIResponse(True, 202, {"job_id": "old"})
    accepted(response)
    queue.cancel(job.id)
    before = vars(job).copy()
    accepted(response)
    queue_manager.handle_backend_job_sync({"jobs": [
        {"id": "old", "state": "failed", "model": "late", "error_class": "vendor"},
    ]})
    service.cancel_job.assert_called_once_with("old")
    assert vars(job) == before


@pytest.mark.parametrize("other_running", [False, True])
def test_cancel_recon_download_ends_progress_in_origin_scene(service, monkeypatch, other_running):
    from mixar.modules.moodboard.core import generate_progress, scene_recon_imagegen_bridge as recon

    tab = SimpleNamespace(stage_name="Generating", stage_detail="Creating image")
    origin = SimpleNamespace(name="A", mixie_scene_recon_is_generating=True, mixie_scene_recon_error="",
                             mixie_moodboard_sidebar=SimpleNamespace(tab_scene_recon=tab))
    shown = SimpleNamespace(name="B", mixie_scene_recon_is_generating=other_running)
    bpy = queue_download.bpy
    for module in (queue_manager, generate_progress, recon):
        monkeypatch.setattr(module, "bpy", bpy)
    monkeypatch.setattr(bpy.data, "scenes", {"A": origin, "B": shown})
    monkeypatch.setattr(bpy.context, "scene", origin)
    wm = bpy.context.window_manager
    monkeypatch.setattr(wm, "mixie_scene_recon_generate_progress", 0.5, raising=False)
    error = Mock()
    job = recon.enqueue_imagegen_for_recon(prompt="room", recon_params={}, on_error=error)
    job.state = JobState.RUNNING_DOWNLOAD
    bpy.context.scene = shown
    queue_manager.get_queue(job.feature_key).cancel(job.id)
    assert not origin.mixie_scene_recon_is_generating
    assert origin.mixie_scene_recon_error == job.error != ""
    assert (tab.stage_name, tab.stage_detail) == ("", "")
    assert shown.mixie_scene_recon_is_generating == other_running
    assert wm.mixie_scene_recon_generate_progress == (0.5 if other_running else 0.0)
    error.assert_not_called()


@pytest.mark.parametrize("stage", ["prompt", "reconstruction"])
def test_cancel_keeps_other_reconstruction_in_same_scene_running(service, monkeypatch, stage):
    from mixar.modules.moodboard.core import scene_recon_imagegen_bridge as recon
    from mixar.modules.moodboard.core.scene_recon_queue import SceneReconJob

    scene = SimpleNamespace(name="A", mixie_scene_recon_is_generating=True, mixie_scene_recon_error="")
    bpy = queue_download.bpy
    monkeypatch.setattr(queue_manager, "bpy", bpy)
    monkeypatch.setattr(bpy.data, "scenes", {"A": scene})
    monkeypatch.setattr(bpy.context, "scene", scene)
    job = recon.enqueue_imagegen_for_recon(prompt="room", recon_params={})
    if stage == "prompt":
        assert recon.enqueue_imagegen_for_recon(prompt="garden", recon_params={})
    else:
        assert queue_manager.get_queue("scene_recon").submit(SceneReconJob())
    queue_manager.get_queue(job.feature_key).cancel(job.id)
    assert scene.mixie_scene_recon_is_generating
    assert scene.mixie_scene_recon_error == ""


@pytest.fixture
def model_card(monkeypatch):
    from mixar.modules.moodboard.core import node_job_bridge as bridge

    node = SimpleNamespace(node_id="card", state="DRAFT", job_id="", error="")
    scene = SimpleNamespace(mixie_moodboard_action_nodes=[node])
    monkeypatch.setattr(bridge, "bpy", queue_download.bpy)
    monkeypatch.setattr(queue_manager, "bpy", queue_download.bpy)
    monkeypatch.setattr(bridge.bpy.data, "scenes", {"Scene": scene})

    def submit(mode):
        bridge.ensure_graph_listener(mode)
        job = AsyncGLBJob(scene_name="Scene", graph_node_id=node.node_id)
        assert queue_manager.get_queue(mode).submit(job)
        return job

    return scene, node, submit


@pytest.mark.parametrize("state", ["cancelled", "succeeded", "failed", "dlq"])
def test_terminal_push_resyncs_cancelled_card_restored_by_undo(service, model_card, state):
    from mixar.modules.moodboard.core import node_job_bridge as bridge

    scene, card, submit = model_card
    submit("model_3d")
    service.enqueue.call_args.kwargs["on_success"](APIResponse(True, 202, {"job_id": "old"}))
    card.label = "Renamed"
    restored = SimpleNamespace(**vars(card))
    assert bridge.cancel_node_job(card.node_id)
    scene.mixie_moodboard_action_nodes = [restored]
    assert restored.state == "RUNNING"
    assert queue_manager.handle_backend_job_update({"job_id": "old", "state": state})
    assert (restored.label, restored.job_id, restored.state) == ("Renamed", "old", "CANCELLED")


def test_late_cancel_update_leaves_the_card_with_its_retry(service, model_card):
    from mixar.modules.moodboard.core import node_job_bridge as bridge

    _, node, submit = model_card
    old = submit("model_3d")
    accepted = service.enqueue.call_args.kwargs["on_success"]
    assert bridge.cancel_node_job(node.node_id)
    assert (node.state, node.job_id) == ("CANCELLED", old.id)

    retry = submit("image_to_3d_pro")
    node.job_id, node.state = retry.id, "QUEUED"  # run_action_node after submit
    service.enqueue.call_args.kwargs["on_success"](APIResponse(True, 202, {"job_id": "new"}))
    accepted(APIResponse(True, 202, {"job_id": "old"}))
    service.cancel_job.assert_called_once_with("old")
    assert queue_manager.handle_backend_job_update({"job_id": "old", "state": "cancelled"})
    assert old.backend_status == ""
    assert queue_manager.get_queue("model_3d").submit(AsyncGLBJob(label="another model"))
    assert (node.state, node.job_id, node.error) == ("RUNNING", "new", "")
