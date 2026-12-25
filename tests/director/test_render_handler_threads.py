# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Blender calls the render handlers on its render job thread.

They may only set plain fields on the job; the RNA progress write, the redraw
and the end of the pass belong to the main-thread poll timer.
"""

from threading import Thread
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mixar.modules.common.render_coordinator import core as slot
from mixar.modules.director.core import render_outputs as director

SCENE = SimpleNamespace(session_uid=7, frame_current=5)
POLL = director._NEXT_PASS_POLL_SECONDS


@pytest.fixture
def render(monkeypatch):
    """A job on frames 1-10 of the first of two passes, with Blender rendering."""
    bpy = MagicMock()
    bpy.app.is_job_running.return_value = False
    monkeypatch.setattr(director, "bpy", bpy)
    monkeypatch.setattr(slot, "bpy", bpy)
    monkeypatch.setattr(slot, "_active", None)
    target = MagicMock(frame_start=1, frame_end=10)
    monkeypatch.setattr(director, "_job_target", lambda _job: (MagicMock(), target))
    monkeypatch.setattr(director, "_restore_active_pass", MagicMock())
    monkeypatch.setattr(director, "configure_render_pass", MagicMock(return_value=""))
    monkeypatch.setattr(director, "_job", {
        "reservation": slot.acquire("director-guides"), "scene_uid": 7, "kinds": ("BEAUTY", "CLAY"),
        "index": 0, "completed": 0, "configured": False, "view_layer_name": "ViewLayer",
    })
    director._start_current_pass()
    bpy.app.is_job_running.return_value = True
    timer = bpy.app.timers.register.call_args
    poll = timer.args[0] if timer else None
    bpy.reset_mock()
    target.reset_mock()
    return SimpleNamespace(bpy=bpy, target=target, poll=poll)


def _on_render_thread(handler, scene=SCENE):
    thread = Thread(target=handler, args=(scene,))
    thread.start()
    thread.join()


@pytest.mark.parametrize("handler", ["_on_render_write", "_on_render_complete", "_on_render_cancel"])
def test_render_handlers_touch_no_blender_state(render, handler):
    _on_render_thread(getattr(director, handler))
    assert render.bpy.mock_calls == []
    assert render.target.mock_calls == []


def test_the_poll_timer_shows_each_written_frame_once(render):
    assert render.poll() == POLL
    render.target.set_status.assert_not_called()
    _on_render_thread(director._on_render_write)
    assert render.poll() == POLL
    assert render.poll() == POLL
    render.target.set_status.assert_called_once_with(progress=0.25)


def test_a_finished_pass_waits_for_the_render_job_then_starts_the_next(render, monkeypatch):
    monkeypatch.setattr(director, "_resolved_movie_path", lambda path: path)
    monkeypatch.setattr(director, "_record_output", MagicMock())
    queue_next = MagicMock()
    monkeypatch.setattr(director, "_queue_next_pass", queue_next)
    _on_render_thread(director._on_render_complete)
    assert render.poll() == POLL
    queue_next.assert_not_called()
    render.bpy.app.is_job_running.return_value = False
    assert render.poll() is None
    queue_next.assert_called_once_with(render.target)
    assert director._job["index"] == director._job["completed"] == 1


def test_a_cancelled_pass_ends_the_job(render):
    _on_render_thread(director._on_render_write)
    _on_render_thread(director._on_render_cancel)
    render.bpy.app.is_job_running.return_value = False
    assert render.poll() is None
    assert director._job is None
    render.target.set_status.assert_called_with(
        running=False, progress=0.0, status="Shot render canceled")


def test_a_render_that_ends_without_a_handler_call_fails_the_job(render):
    """Blender returns before the first frame when the movie cannot be opened."""
    render.bpy.app.is_job_running.return_value = False
    assert render.poll() == POLL
    director._job["pass_started"] -= director._NEXT_PASS_TIMEOUT_SECONDS
    assert render.poll() is None
    assert director._job is None
    status = render.target.set_status.call_args.kwargs
    assert status["running"] is False and status["progress"] == 0.0
    assert status["status"].startswith("Render failed")


def test_another_scenes_render_is_ignored(render):
    other = SimpleNamespace(session_uid=8, frame_current=5)
    _on_render_thread(director._on_render_write, other)
    _on_render_thread(director._on_render_complete, other)
    assert render.poll() == POLL
    render.target.set_status.assert_not_called()
