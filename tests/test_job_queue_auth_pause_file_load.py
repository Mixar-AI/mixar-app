# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A queue paused for sign-in must resume even if a file was opened meanwhile.

Opening a file drops every timer that is not persistent. The watcher that
resumes a paused queue went with it while its "already running" flag stayed
set, so every later generation of that feature waited until a restart.
"""

import sys
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "src" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

import bpy

bpy.types.Panel.bl_rna = SimpleNamespace(
    properties={"bl_space_type": SimpleNamespace(enum_items=[])}
)

import mixar.modules.auth.core.auth  # noqa: F401 - patched by name below
from mixar.modules.common.api.exceptions import AuthenticationError
from mixar.modules.common.job_queue.core import auth_watcher as AW
from mixar.modules.common.job_queue.core import queue_manager as QM
from mixar.modules.common.job_queue.core.job import Job, JobState


class _Timers:
    """``bpy.app.timers`` as far as a file load is concerned."""

    def __init__(self):
        self.entries = {}

    def register(self, fn, *, first_interval=0.0, persistent=False):
        self.entries[fn] = persistent

    def unregister(self, fn):
        self.entries.pop(fn, None)

    def is_registered(self, fn):
        return fn in self.entries

    def open_file(self):
        self.entries = {fn: keep for fn, keep in self.entries.items() if keep}

    def fire(self):
        """Two passes: one tick asks for the token, the next reads the answer."""
        for _ in range(2):
            for fn in list(self.entries):
                if fn() is None:
                    self.entries.pop(fn, None)


class _SubmitJob(Job):
    refusal = None

    def submit(self, on_success, on_error):
        if self.refusal is not None:
            on_error(self.refusal)
        else:
            on_success({})

    def parse_submit_response(self, response):
        self.backend_job_id = "backend-1"

    def parse_poll_response(self, response):  # pragma: no cover - unused
        raise NotImplementedError


@pytest.fixture
def timers(monkeypatch):
    fake = _Timers()
    # Test files install their own bpy stub, so patch the ones in use.
    monkeypatch.setattr(QM.bpy.app, "timers", fake)
    monkeypatch.setattr(AW.bpy.app, "timers", fake)
    monkeypatch.setattr(QM, "redraw_3d_views", lambda: None)
    monkeypatch.setattr(QM, "_ensure_sync_watchdog", lambda: None)
    monkeypatch.setattr(AW, "_pending", None)

    def check_now(target, *args):  # the token is read on a worker thread
        done = Future()
        done.set_result(target(*args))
        return done
    monkeypatch.setattr(AW, "submit_refresh", check_now)
    QM._queues.clear()
    yield fake
    QM._queues.clear()


def test_paused_queue_resumes_after_a_file_was_opened(timers, monkeypatch):
    token = {"value": None}
    monkeypatch.setattr("mixar.modules.auth.core.auth.get_access_token", lambda: token["value"])
    queue = QM.get_queue("imagegen")
    expired = _SubmitJob(label="before")
    expired.refusal = AuthenticationError("401")
    queue.submit(expired)
    assert expired.state == JobState.PAUSED_AUTH

    timers.open_file()
    queue.clear_all()
    waiting = _SubmitJob(label="after")
    queue.submit(waiting)
    timers.fire()
    assert waiting.state == JobState.PENDING, "still signed out"

    token["value"] = "fresh"
    timers.fire()

    assert not queue.is_auth_paused()
    assert waiting.state == JobState.RUNNING_POLL
    assert not timers.is_registered(AW._tick), "nothing is paused any more"


def test_watcher_can_start_again_after_it_resumed_a_queue(timers, monkeypatch):
    monkeypatch.setattr("mixar.modules.auth.core.auth.get_access_token", lambda: "fresh")
    queue = QM.get_queue("imagegen")
    for label in ("first", "second"):
        job = _SubmitJob(label=label)
        job.refusal = AuthenticationError("401")
        queue.submit(job)
        assert timers.is_registered(AW._tick)
        job.refusal = None
        timers.fire()
        assert job.state == JobState.RUNNING_POLL
