# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The sync watchdog must keep reconciling jobs after a file was opened.

Opening a file drops every timer that is not persistent. When that happened
while a generation was running, the watchdog was gone but still marked as
registered, so for the rest of the session a missed ``job.update`` push left a
job running forever: no reconcile, no REST fallback, no timeout.
"""

import sys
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

from mixar.modules.common.job_queue.core import queue_manager as QM
from mixar.modules.common.job_queue.core.job import Job, JobState


class _Timers:
    """``bpy.app.timers`` as far as a file load is concerned."""

    def __init__(self):
        self.entries = {}

    def register(self, fn, *, first_interval=0.0, persistent=False):
        self.entries[fn] = persistent

    def is_registered(self, fn):
        return fn in self.entries

    def open_file(self):
        self.entries = {fn: keep for fn, keep in self.entries.items() if keep}

    def fire(self):
        for fn in self.watchdogs():
            if fn() is None:
                self.entries.pop(fn, None)

    def watchdogs(self):
        return [fn for fn in self.entries
                if "_ensure_sync_watchdog" in getattr(fn, "__qualname__", "")]


class _SubmitJob(Job):
    def submit(self, on_success, on_error):
        on_success({})

    def parse_submit_response(self, response):
        self.backend_job_id = "backend-" + self.id

    def parse_poll_response(self, response):  # pragma: no cover - unused
        raise NotImplementedError


@pytest.fixture
def timers(monkeypatch):
    fake = _Timers()
    monkeypatch.setattr(QM.bpy.app, "timers", fake)
    monkeypatch.setattr(QM, "redraw_3d_views", lambda: None)
    monkeypatch.setattr(
        QM.FeatureQueue, "_cancel_on_backend", staticmethod(lambda _id: None),
    )
    monkeypatch.setattr(QM, "_sync_watchdog_registered", False)
    QM._queues.clear()
    yield fake
    QM._queues.clear()


@pytest.fixture
def syncs(monkeypatch):
    calls = []
    monkeypatch.setattr(
        QM, "_request_backend_job_sync", lambda: calls.append(1) or True,
    )
    return calls


def test_job_started_after_opening_a_file_is_still_reconciled(timers, syncs):
    queue = QM.get_queue("model_3d")
    queue.submit(_SubmitJob(label="before"))
    timers.fire()
    assert syncs, "the watchdog reconciles the first job"

    timers.open_file()
    queue.clear_all()
    syncs.clear()
    job = _SubmitJob(label="after")
    queue.submit(job)
    timers.fire()

    assert syncs, "the job opened with the new file is reconciled too"
    assert len(timers.watchdogs()) == 1

    # Its wall-clock deadline is enforced by the same tick.
    job.poll_start_time -= QM.MAX_POLL_DURATION + 1
    timers.fire()
    assert job.state == JobState.FAILED


def test_watchdog_stops_after_a_file_load_with_nothing_running(timers, syncs):
    queue = QM.get_queue("model_3d")
    queue.submit(_SubmitJob(label="before"))
    timers.open_file()
    queue.clear_all()

    timers.fire()

    assert not timers.watchdogs()
    assert not syncs
    # And it starts again for the next job.
    queue.submit(_SubmitJob(label="after"))
    timers.fire()
    assert syncs
