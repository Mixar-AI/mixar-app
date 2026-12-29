# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""The image that starts a scene reconstruction loads on the main thread.

Its download runs on a worker, which may only write the temporary file; the
Blender image is created by the main-thread timer that chains the job, and the
file is removed on every path.
"""

from contextlib import nullcontext
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mixar.modules.common.utils import image_utils
from mixar.modules.moodboard.core import scene_recon_imagegen_bridge as bridge
from mixar.modules.moodboard.core import scene_recon_submission


def test_refused_reconstruction_keeps_the_running_collection(monkeypatch):
    from mixar.modules.moodboard.core import scene_importer, scene_recon_queue

    a, b = SimpleNamespace(name="A"), SimpleNamespace(name="B")
    enqueue = MagicMock(side_effect=[object(), None])
    monkeypatch.setattr(scene_recon_queue, "enqueue_scene_recon_job", enqueue)
    monkeypatch.setattr(scene_recon_submission, "on_prompt_error", MagicMock())
    monkeypatch.setattr(scene_importer, "init_scene", MagicMock())

    assert scene_recon_submission.submit_recon_job(a, None, b"image", True, 100)
    scene_importer.init_scene.assert_called_once()
    a.name = "Renamed"
    assert not scene_recon_submission.submit_recon_job(b, None, b"image", True, 100)
    scene_importer.init_scene.assert_called_once()


@pytest.fixture
def run(monkeypatch, tmp_path):
    """Download on the real worker thread; return the timer it registered."""
    state = SimpleNamespace(file=tmp_path / "image.png", load_threads=[],
                            on_done=MagicMock(), on_error=MagicMock(), submit=MagicMock())
    timers = []
    bpy = MagicMock()
    bpy.app.timers.register.side_effect = lambda fn, **_kw: timers.append(fn)

    def load(path, **_kw):
        state.load_threads.append(threading.current_thread())
        return MagicMock()

    def urlopen(_url, timeout=0):
        return nullcontext(SimpleNamespace(read=lambda: b"png"))

    def temp_file(**_kw):
        return open(state.file, "wb")

    bpy.data.images.load.side_effect = load
    monkeypatch.setattr(bridge, "bpy", bpy)
    monkeypatch.setattr(image_utils, "bpy", bpy)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(image_utils.tempfile, "NamedTemporaryFile", temp_file)
    monkeypatch.setattr(image_utils, "add_image_to_moodboard", MagicMock())
    monkeypatch.setattr(image_utils, "compress_image_for_upload", lambda _img: b"jpeg")
    monkeypatch.setattr(scene_recon_submission, "submit_recon_job", state.submit)
    monkeypatch.setattr(bridge, "pinned_to_job", lambda _job: nullcontext())

    def start():
        state.job = bridge._SceneReconImageGenJob(
            state=bridge.JobState.RUNNING_DOWNLOAD, _image_urls=["https://example.test/a.png"],
            prompt_text="room", _sidebar_available=False,
        )
        before = set(threading.enumerate())
        state.job.handle_result([], state.on_done, state.on_error)
        for thread in set(threading.enumerate()) - before:
            thread.join(10)
        (timer,) = timers
        return timer

    state.start = start
    state.bpy = bpy
    return state


def test_the_worker_only_downloads_and_the_timer_loads(run):
    timer = run.start()
    assert run.load_threads == []
    assert run.file.read_bytes() == b"png"
    assert timer() is None
    assert run.load_threads == [threading.main_thread()]
    run.submit.assert_called_once()
    run.on_done.assert_called_once()
    run.on_error.assert_not_called()
    assert not run.file.exists()


def test_a_failed_load_reports_and_removes_the_file(run):
    timer = run.start()
    run.bpy.data.images.load.side_effect = RuntimeError("bad image")
    assert timer() is None
    run.on_error.assert_called_once()
    run.submit.assert_not_called()
    assert not run.file.exists()


def test_cancel_before_the_timer_only_removes_the_download(run):
    timer = run.start()
    run.job.state = bridge.JobState.CANCELLED
    assert timer() is None
    assert run.load_threads == []
    image_utils.add_image_to_moodboard.assert_not_called()
    run.submit.assert_not_called()
    run.on_done.assert_not_called()
    run.on_error.assert_not_called()
    assert not run.file.exists()


def test_a_closed_tab_removes_the_file_without_loading(run, monkeypatch):
    timer = run.start()
    monkeypatch.setattr(bridge, "pinned_to_job", MagicMock(side_effect=RuntimeError("tab closed")))
    assert timer() is None
    run.on_error.assert_called_once()
    assert run.load_threads == []
    assert not run.file.exists()


def test_a_failed_download_reports_from_the_main_thread(run, monkeypatch):
    monkeypatch.setattr(image_utils, "download_image_to_tempfile",
                        MagicMock(side_effect=OSError("offline")))
    timer = run.start()
    run.on_error.assert_not_called()
    assert timer() is None
    run.on_error.assert_called_once()
