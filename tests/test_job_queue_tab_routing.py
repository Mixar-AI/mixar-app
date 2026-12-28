# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Feature queues with their own listeners deliver to the job's tab.

Mesh segmentation, scene reconstruction and Lookdev360 each wrote progress flags, status text and results through
``bpy.context.scene`` from listeners and poll/result callbacks. With parallel
scene tabs that is whichever tab the window shows, not the tab that submitted
the job — the same defect as Detect Views in prod 4.2.3 (session 0eb90899),
where a multi-view group landed on another tab's moodboard and the agent's tab
stayed "Detecting views..." forever.
"""

import sys
from pathlib import Path
from queue import Queue
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "src" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

from mixar.modules.common.job_queue.core import helpers as HELPERS
from mixar.modules.common.job_queue.core import queue_download
from mixar.modules.common.job_queue.core.job import Job, JobState


class _Scenes:
    def __init__(self, *scenes):
        self._by_name = {s.name: s for s in scenes}

    def get(self, name):
        return self._by_name.get(name)

    def __iter__(self):
        return iter(list(self._by_name.values()))

    def drop(self, name):
        self._by_name.pop(name)


def _sidebar():
    tab = SimpleNamespace(stage_name="", stage_detail="", error_text="")
    return SimpleNamespace(tab_scene_recon=tab)


class _Tab(SimpleNamespace):
    def get(self, key):
        return vars(self).get(key)

    def __setitem__(self, key, value):
        vars(self)[key] = value


def _tab(name):
    return _Tab(
        name=name, mixie_session_id="", mixie_moodboard_sidebar=_sidebar(),
    )


@pytest.fixture
def tabs(monkeypatch):
    """Job tab ``A`` is in the background; the window shows ``B``."""
    a, b = _tab("A"), _tab("B")
    a.session_uid, b.session_uid = 11, 12
    scenes = _Scenes(a, b)
    bpy = queue_download.bpy
    window = _CountingWindow(b)
    monkeypatch.setattr(bpy.data, "scenes", scenes, raising=False)
    monkeypatch.setattr(bpy.context, "scene", b, raising=False)
    monkeypatch.setattr(bpy.context, "window", window, raising=False)
    monkeypatch.setattr(
        bpy.context, "window_manager", SimpleNamespace(windows=[window]), raising=False)
    return SimpleNamespace(a=a, b=b, scenes=scenes, window=window)


class _Queue:
    def __init__(self, *jobs):
        self.jobs = list(jobs)

    def snapshot(self):
        return list(self.jobs)

    def has_active_work(self):
        return any(j.state == JobState.RUNNING_POLL for j in self.jobs)


@pytest.fixture
def manual_queue(tabs, monkeypatch):
    from mixar.modules.common.job_queue.core import queue_manager

    bpy = queue_download.bpy
    monkeypatch.setattr(queue_manager, "bpy", bpy)
    monkeypatch.setattr(bpy.context, "scene", tabs.a)
    queue = queue_manager.FeatureQueue("image_gen")
    monkeypatch.setattr(queue, "_notify_enqueue_toast", lambda job: None)
    monkeypatch.setattr(queue, "_notify", lambda: None)
    monkeypatch.setattr(queue, "_pump", lambda: None)
    return queue


@pytest.mark.parametrize("change", ["rename", "undo", "duplicate", "component"])
def test_manual_image_follows_tab_through_download(tabs, manual_queue, monkeypatch, change):
    from mixar.bootstrap import generation_catalog_cache
    from mixar.modules.common import generation_params
    from mixar.modules.common.job_queue.core import generic_jobs, image_results
    from mixar.modules.common.utils import image_utils
    from mixar.modules.moodboard.core import node_execution, node_job_bridge

    bpy = queue_download.bpy
    apply = Queue()
    monkeypatch.setattr(image_results.bpy.app.timers, "register",
                        lambda fn, **kw: apply.put(fn))
    monkeypatch.setattr(image_utils, "download_image_to_tempfile", lambda *a, **kw: ("fake", 1))
    monkeypatch.setattr(image_utils, "cleanup_temp_image", lambda path: None)
    image = SimpleNamespace(name="Picture")
    monkeypatch.setattr(image_utils, "load_image_from_file", lambda *a, **kw: image)
    tabs.a.mixie_moodboard_images, tabs.b.mixie_moodboard_images = [], []

    def add_image(img, prompt, *, scene, job_handle):
        scene.mixie_moodboard_images.append(SimpleNamespace(
            image=img, mixar_job_handle=job_handle, embedded_node_id=""))

    monkeypatch.setattr(image_utils, "add_image_to_moodboard", add_image)
    node = SimpleNamespace(node_id="card", action_type="IMAGE_GEN", prompt="sky",
                           state="RUNNING", job_id="", error="", result_names="")
    tabs.a.mixie_moodboard_action_nodes = [node]
    tabs.b.mixie_moodboard_action_nodes = []
    monkeypatch.setattr(node_job_bridge, "ensure_pulse_timer", lambda: None)
    monkeypatch.setattr(node_job_bridge, "_redraw_mixie_areas", lambda: None)
    monkeypatch.setattr(generation_catalog_cache, "get_model", lambda *a: {})
    monkeypatch.setattr(generation_params, "resolve_service_key", lambda *a: "image_gen")
    monkeypatch.setattr(generation_params, "resolve_model_slug", lambda *a: "model")
    monkeypatch.setattr(node_execution, "input_media_items", lambda *a: [])
    monkeypatch.setattr(node_execution, "collect_node_params", lambda node: {})
    monkeypatch.setattr(node_execution, "ensure_graph_listener", lambda key: None)
    monkeypatch.setattr(node_execution, "enqueue_generation", lambda **kw: generic_jobs.SyncImageJob(
        graph_node_id=kw["graph_node_id"], _on_imported_hook=kw["on_imported"]))
    job, _ = node_execution._run_image(bpy.context, node, None)
    if change == "component":
        from mixar.modules.moodboard.core.character_components import make_component_result_hook
        job._on_images_added_hook = make_component_result_hook(
            source_item_id="source", source_component_id="mask", component_name="Hat")
    assert manual_queue.submit(job)
    node.job_id = job.id
    job._image_urls, job.state = ["https://example.org/p.png"], JobState.RUNNING_DOWNLOAD
    done, errors = [], []
    job.handle_result([], done.append, errors.append)
    callback = apply.get(timeout=5)
    if change == "undo":
        from mixar.modules.space_mixie_chat.core import undo_tab_guard
        saved = undo_tab_guard.snapshot_live_state(tabs.scenes)
        del tabs.a.mixar_scene_id  # The previous step predates the first Generate.
        undo_tab_guard.restore_live_state(tabs.scenes, saved, {})
    else:
        tabs.a.name, tabs.b.name = "Renamed", "A"
        if change == "duplicate":
            tabs.b.mixar_scene_id = tabs.a.mixar_scene_id
        bpy.data.scenes = _Scenes(tabs.b, tabs.a)
    bpy.context.scene = tabs.b
    callback()
    assert errors == []
    item, = tabs.a.mixie_moodboard_images
    assert item.image is node.preview_image is image
    assert item.embedded_node_id == node.node_id
    assert not tabs.b.mixie_moodboard_images
    if change == "component":
        assert (item.component_name, item.component_source_segment_id) == ("Hat", "mask")
    assert done == ["Picture"]
    job.state = JobState.SUCCESS
    node_job_bridge.sync_graph_jobs(manual_queue)
    assert (node.state, node.result_names) == ("SUCCESS", "Picture")
    assert tabs.window.scene is tabs.b


@pytest.mark.parametrize("cancel", [False, True])
def test_world_import_and_card_stay_together_after_rename(tabs, manual_queue, monkeypatch, tmp_path, cancel):
    from mixar.modules.moodboard.core import world_labs_importer, world_labs_queue as worlds
    from mixar.modules.common.utils import undo

    node = SimpleNamespace(node_id="card", action_type="WORLD_LABS", result_names="")
    tabs.a.mixie_moodboard_action_nodes = [node]
    job = worlds.WorldLabsJob(graph_node_id=node.node_id, state=JobState.RUNNING_DOWNLOAD)
    assert manual_queue.submit(job)
    files = [{"type": kind, "url": kind} for kind in ("SPZ", "GLB", "PANO")]
    monkeypatch.setattr(worlds.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(worlds, "_download_bytes", lambda url: b"fixture")
    imports, steps, done = [], [], []

    def import_world(*args, **kwargs):
        imports.append(tabs.window.scene)
        return ["Splat", "Collider"]

    monkeypatch.setattr(world_labs_importer, "import_world_labs_world", import_world)
    monkeypatch.setattr(worlds, "_import_pano_to_moodboard", lambda path: imports.append(tabs.window.scene))
    monkeypatch.setattr(undo, "push_undo_step", lambda msg, scene: steps.append(scene))
    callbacks = Queue()
    monkeypatch.setattr(worlds.bpy.app.timers, "register", lambda fn, **kw: callbacks.put(fn))
    job.handle_result(files, done.append, pytest.fail)
    callback = callbacks.get(timeout=5)
    if cancel:
        manual_queue.cancel(job.id)
    tabs.a.name = "Renamed"
    queue_download.bpy.data.scenes = _Scenes(tabs.a, tabs.b)
    callback()
    assert not list(tmp_path.iterdir())
    if cancel:
        assert not (imports or steps or done or node.result_names)
    else:
        assert imports == [tabs.a, tabs.a] and steps == [tabs.a]
        assert done == [node.result_names] == ["Splat, Collider"]
    assert tabs.window.scene is tabs.b
    assert tabs.window.view_layer == "Detail"


def test_model_import_and_recovery_follow_scene_id_after_rename(tabs, manual_queue, monkeypatch, tmp_path):
    from mixar.modules.common.job_queue.core.generic_jobs import AsyncGLBJob
    from mixar.modules.session_recovery import jobs

    bpy = queue_download.bpy
    job = AsyncGLBJob(backend_job_id="model", state=JobState.RUNNING_DOWNLOAD)
    assert manual_queue.submit(job)
    record, = jobs.describe([job])
    classes = {"AsyncGLBJob": AsyncGLBJob}
    tabs.a.name, tabs.b.name = "Renamed", "A"
    bpy.data.scenes = _Scenes(tabs.b, tabs.a)
    restored = jobs.rebuild(record, classes)
    assert queue_download.job_scene(restored) is tabs.a
    seen = []
    monkeypatch.setattr(queue_download, "_render_running", lambda: False)
    monkeypatch.setattr(queue_download, "import_file", lambda *args: "Part")
    monkeypatch.setattr(queue_download, "_request_save_point", lambda job: None)
    job._on_imported_hook = lambda job, names: seen.append((names, tabs.window.scene))
    manual_queue._finish_import(job, str(tmp_path / "test.glb"), "GLB")
    assert seen == [("Part", tabs.a)]
    assert tabs.window.scene is tabs.b
    bpy.data.scenes.drop("Renamed")
    assert queue_download.job_scene(job) is None
    assert queue_download.job_scene(restored) is None
    legacy = {"cls": "AsyncGLBJob", "scene_name": "A", "backend_job_id": "old"}
    assert queue_download.job_scene(jobs.rebuild(legacy, classes)) is tabs.b


_LISTENERS = [
    ("mixar.modules.mesh_segment.core.mesh_segment_queue",
     "mixie_mesh_segment_is_processing"),
    ("mixar.modules.moodboard.core.scene_recon_queue",
     "mixie_scene_recon_is_generating"),
    ("mixar.modules.moodboard.core.lookdev360_queue",
     "mixie_lookdev360_is_generating"),
]


@pytest.mark.parametrize("module_name, flag", _LISTENERS)
def test_queue_flag_follows_the_job_tab_not_the_shown_tab(tabs, module_name, flag):
    import importlib

    module = importlib.import_module(module_name)
    job = Job(scene_name="A", state=JobState.RUNNING_POLL)
    queue = _Queue(job)

    module._on_queue_changed(queue)
    assert getattr(tabs.a, flag) is True
    assert getattr(tabs.b, flag, False) is False

    job.state = JobState.SUCCESS
    module._on_queue_changed(queue)
    assert getattr(tabs.a, flag) is False


def test_failed_job_callback_runs_once_in_its_own_tab(tabs):
    seen = []
    job = Job(scene_name="A", state=JobState.FAILED, error="boom")
    job._on_error_callback = lambda msg: seen.append((msg, tabs.window.scene.name))
    queue = _Queue(job)

    HELPERS.fire_failed_job_callbacks(queue, "default")
    HELPERS.fire_failed_job_callbacks(queue, "default")

    assert seen == [("boom", "A")]
    # The pin is released: the window shows the user's tab again.
    assert tabs.window.scene is tabs.b


def test_failed_job_of_a_closed_tab_reports_nowhere(tabs):
    seen = []
    job = Job(scene_name="A", state=JobState.FAILED, error="boom")
    job._on_error_callback = seen.append
    tabs.scenes.drop("A")

    HELPERS.fire_failed_job_callbacks(_Queue(job), "default")

    assert seen == []
    assert tabs.window.scene is tabs.b


def test_scene_recon_stage_text_goes_to_the_job_tab(tabs):
    from mixar.modules.moodboard.core import scene_recon_queue

    scene_recon_queue._update_tab_status(Job(scene_name="A"), stage_detail="Parsing scene...")

    assert tabs.a.mixie_moodboard_sidebar.tab_scene_recon.stage_detail == "Parsing scene..."
    assert tabs.b.mixie_moodboard_sidebar.tab_scene_recon.stage_detail == ""


def test_mesh_segment_progress_goes_to_the_job_tab(tabs):
    from mixar.modules.mesh_segment.core.mesh_segment_queue import MeshSegmentJob

    job = MeshSegmentJob(scene_name="A")
    job.parse_poll_response(SimpleNamespace(data={"data": {"status": "PENDING"}}))

    assert tabs.a.mixie_mesh_segment_status == "pending"
    assert not hasattr(tabs.b, "mixie_mesh_segment_status")


@pytest.fixture
def settle():
    """Drive the named module listeners idle at teardown: they keep state."""
    import importlib

    modules = []
    yield lambda name: modules.append(importlib.import_module(name)) or modules[-1]
    for module in modules:
        module._on_queue_changed(_Queue())


def test_hand_raised_recon_flag_survives_another_tabs_recon(tabs, settle):
    """Scene recon from a prompt raises the flag by hand while the image
    generates, before any recon job exists. A recon in another tab finishing
    must not drop it, or the chat poll announces success mid-run."""
    module = settle("mixar.modules.moodboard.core.scene_recon_queue")
    tabs.a.mixie_scene_recon_is_generating = True
    job_b = Job(scene_name="B", state=JobState.RUNNING_POLL)
    queue = _Queue(job_b)

    module._on_queue_changed(queue)
    assert tabs.a.mixie_scene_recon_is_generating is True
    assert tabs.b.mixie_scene_recon_is_generating is True

    job_b.state = JobState.SUCCESS
    module._on_queue_changed(queue)
    assert tabs.a.mixie_scene_recon_is_generating is True
    assert tabs.b.mixie_scene_recon_is_generating is False

    # A's chained recon job takes the flag over and releases it when done.
    job_a = Job(scene_name="A", state=JobState.RUNNING_POLL)
    queue.jobs.append(job_a)
    module._on_queue_changed(queue)
    job_a.state = JobState.SUCCESS
    module._on_queue_changed(queue)
    assert tabs.a.mixie_scene_recon_is_generating is False


@pytest.mark.parametrize("module_name, error_attr", [
    ("mixar.modules.moodboard.core.lookdev360_queue", "mixie_lookdev360_error"),
    ("mixar.modules.mesh_segment.core.mesh_segment_queue", "mixie_mesh_segment_error"),
])
def test_old_error_cleared_when_a_tab_starts_beside_a_running_one(
    tabs, settle, module_name, error_attr,
):
    module = settle(module_name)
    setattr(tabs.a, error_attr, "old failure")
    job_b = Job(scene_name="B", state=JobState.RUNNING_POLL)
    queue = _Queue(job_b)
    module._on_queue_changed(queue)
    assert getattr(tabs.a, error_attr) == "old failure"

    queue.jobs.append(Job(scene_name="A", state=JobState.RUNNING_POLL))
    module._on_queue_changed(queue)

    assert getattr(tabs.a, error_attr) == ""


def test_failure_keeps_the_jobs_own_error_text(tabs, settle):
    module = settle("mixar.modules.moodboard.core.lookdev360_queue")
    job = Job(scene_name="A", state=JobState.RUNNING_POLL)
    queue = _Queue(job)
    module._on_queue_changed(queue)

    tabs.a.mixie_lookdev360_error = "Failed to apply textures: no UVs"
    job.state = JobState.FAILED
    module._on_queue_changed(queue)

    assert tabs.a.mixie_lookdev360_is_generating is False
    assert tabs.a.mixie_lookdev360_error == "Failed to apply textures: no UVs"


def test_failure_replaces_an_error_from_before_the_run(tabs, settle):
    module = settle("mixar.modules.moodboard.core.scene_recon_queue")
    tabs.a.mixie_scene_recon_error = "last week's failure"
    job = Job(scene_name="A", state=JobState.RUNNING_POLL)
    queue = _Queue(job)
    module._on_queue_changed(queue)

    job.state = JobState.FAILED
    job.user_message = "Scene reconstruction failed"
    module._on_queue_changed(queue)

    assert tabs.a.mixie_scene_recon_error == "Scene reconstruction failed"


def test_failure_in_one_tab_is_reported_while_another_runs(tabs, settle):
    module = settle("mixar.modules.moodboard.core.lookdev360_queue")
    tabs.a.mixie_lookdev360_error = ""
    job_a = Job(scene_name="A", state=JobState.RUNNING_POLL)
    queue = _Queue(job_a, Job(scene_name="B", state=JobState.RUNNING_POLL))
    module._on_queue_changed(queue)

    job_a.state = JobState.FAILED
    job_a.user_message = "Texture generation failed"
    module._on_queue_changed(queue)

    assert tabs.a.mixie_lookdev360_is_generating is False
    assert tabs.a.mixie_lookdev360_error == "Texture generation failed"
    assert tabs.b.mixie_lookdev360_is_generating is True


class _CountingWindow:
    """A window that counts how often its shown scene is switched."""

    def __init__(self, scene):
        self._scene = scene
        self.view_layer = "Detail"  # Only B has this layer.
        self.switches = 0
        self.screen = SimpleNamespace(areas=[], is_temporary=False)
        self.width = self.height = 1

    @property
    def scene(self):
        return self._scene

    @scene.setter
    def scene(self, value):
        self.switches += 1
        self._scene = value
        self.view_layer = "ViewLayer"


@pytest.fixture
def counting_window(tabs):
    return tabs.window


def test_scene_recon_imports_pin_the_job_tab_once_per_pass(tabs, counting_window, monkeypatch):
    from mixar.modules.moodboard.core import scene_recon_download_helpers as helpers
    from mixar.modules.moodboard.core.scene_recon_queue import SceneReconJob

    monkeypatch.setattr(helpers, "snapshot_object_uids", lambda: set())
    monkeypatch.setattr(helpers, "new_object_names", lambda before: [])
    seen = []
    job = SceneReconJob(scene_name="A", state=JobState.RUNNING_POLL, _active_downloads=1)
    job._on_object_ready = lambda glb, pose, obj_id, label: seen.append(
        (obj_id, counting_window.scene.name))
    job._downloaded_glbs = {i: (b"glb", {}, f"obj{i}") for i in (1, 2)}

    helpers._handle_glb_download(job, b"glb", {}, 0, "obj0")

    assert seen == [(0, "A"), (1, "A"), (2, "A")]
    assert counting_window.switches == 2  # to A and back, once
    assert counting_window.scene is tabs.b


def test_scene_recon_imports_of_a_closed_tab_are_consumed(tabs, counting_window):
    from mixar.modules.moodboard.core import scene_recon_download_helpers as helpers
    from mixar.modules.moodboard.core.scene_recon_queue import SceneReconJob

    seen = []
    job = SceneReconJob(scene_name="A")
    job._on_object_ready = lambda *args: seen.append(args)
    job._downloaded_glbs = {i: (b"glb", {}, f"obj{i}") for i in range(2)}
    tabs.scenes.drop("A")

    helpers.try_import_next(job)

    assert seen == []
    assert job._downloaded_glbs == {} and job._next_import_id == 2
    assert counting_window.switches == 0


def test_scene_recon_bbox_placeholders_pin_the_job_tab_once(tabs, counting_window):
    from mixar.modules.moodboard.core.scene_recon_queue import SceneReconJob

    seen = []
    job = SceneReconJob(scene_name="A")
    job._on_bbox_ready = lambda *args: seen.append((args[4], counting_window.scene.name))
    objects = [{"center": [0, 0, 0], "dimensions": [1, 1, 1], "index": i} for i in range(3)]

    job._emit_bbox_placeholders(objects)

    assert seen == [(0, "A"), (1, "A"), (2, "A")]
    assert counting_window.switches == 2
    assert counting_window.scene is tabs.b
