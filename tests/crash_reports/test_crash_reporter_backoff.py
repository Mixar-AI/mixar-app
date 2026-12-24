# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""The reporter's wait after a "try again later" answer: it doubles from one
heartbeat to the cap, a sent report resets it, the rest of a tick still runs
while it lasts, and a report the server kept refusing is still delivered in the
same session once the server takes it."""

import json
import shutil
import sys
import time
from pathlib import Path

import pytest

from mixar.modules.common.crash_reports.constants import RETRY_MAX_S, TICK_S
from mixar.modules.common.crash_reports.core import reporter as reporter_mod
from mixar.modules.common.crash_reports.core.reporter import LATER, SENT, Reporter

FIXTURES = Path(__file__).parent / "fixtures"
STATIC = {"platform": "windows", "os_version": "Windows 11", "cpu_arch": "x86_64"}
DEVICE = "0123456789abcdef0123456789abcdef"
PID = 4242


class Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self):
        self.now = 5000.0

    def __call__(self) -> float:
        return self.now


class Server:
    """Answers "later" until ``accept`` is set, and records every POST with its time."""

    def __init__(self, clock, outcomes=None):
        self.clock = clock
        self.outcomes = list(outcomes or [])
        self.accept = False
        self.posts = []

    def __call__(self, payload):
        self.posts.append((self.clock.now, payload))
        if self.outcomes:
            return self.outcomes.pop(0)
        return SENT if self.accept else LATER


class Freezes:
    """Stands in for the freeze monitor: counts the polls."""

    path = ""

    def __init__(self):
        self.polls = 0

    def poll(self, context=None):
        self.polls += 1

    def totals(self):
        return {"polls": self.polls}


@pytest.fixture
def rig(tmp_path):
    """A reporter with one crash file to send, a clock and a server."""
    temp = tmp_path / "T"
    temp.mkdir()
    shutil.copy(FIXTURES / "windows_access_violation.crashlog", temp / "mixar.crash.txt")
    clock = Clock()
    server = Server(clock)
    gate = {"open": True}
    reporter = Reporter(state_dir=str(tmp_path / "state"), temp_dirs=[str(temp)], static=STATIC, own_pid=PID,
                        gate=lambda: gate["open"], send=server, device_id=lambda: DEVICE, clock=clock)
    reporter.freezes = Freezes()
    reporter.heartbeat({"app_version": "4.5.16", "open_tabs": 1})
    return reporter, clock, server, gate


def _beat(reporter, clock, beats=1):
    """``beats`` heartbeats, one interval apart; the POSTs they made."""
    made = []
    for _ in range(beats):
        clock.now += TICK_S
        before = len(reporter._send.posts)
        reporter.tick()
        made.append(len(reporter._send.posts) - before)
    return made


def _exception(report_id):
    return {"report_id": report_id, "device_id": "", "kind": "python", "source": "excepthook", "_dedup_key": report_id}


def _breadcrumb(reporter):
    return json.loads(Path(reporter.store.session_path(PID)).read_text(encoding="utf-8"))


def test_the_wait_doubles_from_one_heartbeat(rig):
    reporter, clock, server, _gate = rig
    start = clock.now
    reporter.tick()
    _beat(reporter, clock, beats=40)
    gaps = [later - earlier for (earlier, _), (later, _) in zip(server.posts, server.posts[1:])]
    assert server.posts[0][0] == start
    assert gaps == [TICK_S, 2 * TICK_S, 4 * TICK_S, 8 * TICK_S, 16 * TICK_S]
    assert len({payload["report_id"] for _, payload in server.posts}) == 1  # the one report, kept each time
    assert not reporter.harvest_done


def test_a_refused_report_is_not_sent_on_every_heartbeat(rig):
    reporter, clock, server, _gate = rig
    reporter.tick()
    assert _beat(reporter, clock, beats=7) == [1, 0, 1, 0, 0, 0, 1]


def test_the_wait_stops_growing_at_the_cap(rig):
    reporter, clock, server, _gate = rig
    reporter.tick()
    hour = int(RETRY_MAX_S / TICK_S)
    _beat(reporter, clock, beats=6 * hour)
    gaps = [later - earlier for (earlier, _), (later, _) in zip(server.posts, server.posts[1:])]
    assert max(gaps) == RETRY_MAX_S
    assert gaps[-3:] == [RETRY_MAX_S] * 3
    assert gaps == sorted(gaps)  # never shorter than the wait before it


def test_a_sent_report_resets_the_wait(rig):
    reporter, clock, server, _gate = rig
    reporter.tick()
    _beat(reporter, clock, beats=7)  # waits of 1, 2 and 4 heartbeats served
    assert len(server.posts) == 4
    server.outcomes = [SENT]
    assert _beat(reporter, clock, beats=8)[-1] == 1  # the wait of 8 ends, the crash file goes
    assert reporter.harvest_done
    reporter.enqueue_exception(_exception("py-1"))
    reporter.tick()  # a new report right after a success is tried at once
    assert server.posts[-1][1]["report_id"] == "py-1"
    assert _beat(reporter, clock, beats=3) == [1, 0, 1]  # refused again: back to one heartbeat, then two


def test_a_new_exception_does_not_cut_the_wait_short(rig):
    reporter, clock, server, _gate = rig
    reporter.tick()
    _beat(reporter, clock, beats=3)  # the wait of 4 heartbeats starts on the last of these
    posts = len(server.posts)
    reporter.enqueue_exception(_exception("py-1"))
    reporter.tick()  # the worker is woken at once for a new exception
    assert len(server.posts) == posts
    assert [p["report_id"] for p in reporter.store.pending()] == ["py-1"]  # kept on disk meanwhile
    assert _beat(reporter, clock, beats=3) == [0, 0, 0]
    server.accept = True
    assert _beat(reporter, clock)[0] == 2  # the crash file, then the exception
    assert reporter.store.pending() == []


def test_the_rest_of_a_tick_runs_during_the_wait(rig, tmp_path):
    reporter, clock, server, _gate = rig
    reporter.tick()
    _beat(reporter, clock, beats=3)
    posts, polls = len(server.posts), reporter.freezes.polls
    dump = Path(reporter.store.pyfault_path(PID))
    for tabs in (2, 3):
        dump.write_text("x" * (reporter_mod.PYFAULT_MAX_BYTES + 1), encoding="utf-8")
        reporter.heartbeat({"app_version": "4.5.16", "open_tabs": tabs})
        reporter.enqueue_exception(_exception(f"py-{tabs}"))
        clock.now += TICK_S
        reporter.tick()
        crumb = _breadcrumb(reporter)
        assert crumb["context"]["open_tabs"] == tabs  # the breadcrumb follows every heartbeat
        assert crumb["stalls"] == {"polls": reporter.freezes.polls}
        assert dump.stat().st_size == 0  # this session's faulthandler file is still trimmed
    assert reporter.freezes.polls == polls + 2  # the freeze log is read on every tick
    assert [p["report_id"] for p in reporter.store.pending()] == ["py-2", "py-3"]
    assert len(server.posts) == posts  # and none of it touched the network


def test_a_report_refused_for_a_while_is_delivered_in_the_same_session(rig):
    reporter, clock, server, _gate = rig
    reporter.enqueue_exception(_exception("py-1"))
    reporter.tick()
    _beat(reporter, clock, beats=20)
    refused = len(server.posts)
    assert refused >= 4 and not reporter.harvest_done
    crash_id = server.posts[0][1]["report_id"]
    assert not reporter.store.is_sent(crash_id) and len(reporter.store.pending()) == 1  # both kept
    server.accept = True  # the account now shares usage data
    made = _beat(reporter, clock, beats=int(RETRY_MAX_S / TICK_S))
    assert sum(made) == 2 and made.index(2) <= 16  # one attempt, within the wait that was running
    assert [payload["report_id"] for _, payload in server.posts[refused:]] == [crash_id, "py-1"]
    assert reporter.store.is_sent(crash_id) and reporter.store.pending() == []
    assert reporter.harvest_done
    assert sum(_beat(reporter, clock, beats=10)) == 0  # delivered once


def test_a_closed_gate_clears_the_wait(rig):
    reporter, clock, server, gate = rig
    reporter.tick()
    _beat(reporter, clock, beats=7)
    assert _beat(reporter, clock) == [0]  # inside the wait of 8 heartbeats
    gate["open"] = False  # signed out, or Share Usage Data turned off
    assert _beat(reporter, clock) == [0]
    gate["open"] = True
    server.accept = True
    assert _beat(reporter, clock) == [1]  # what opened the gate may have changed the answer


def test_the_wait_is_measured_on_a_monotonic_clock_by_default(tmp_path):
    reporter = Reporter(state_dir=str(tmp_path / "state"), temp_dirs=[], static=STATIC)
    assert reporter._clock is time.monotonic  # a wall-clock change must not move a wait


def test_a_403_is_an_answer_to_wait_on(monkeypatch):
    class Client:
        status = 403

        def post(self, *args, **kwargs):
            return type("R", (), {"status_code": self.status})()

    client = Client()
    monkeypatch.setitem(sys.modules, "mixar.modules.common.api.client", type(sys)("client_stub"))
    sys.modules["mixar.modules.common.api.client"].get_http_client = lambda: client
    for status in (401, 403, 408, 429, 500, 503):
        client.status = status
        assert reporter_mod.default_send({}) == LATER, status
    client.status = 201
    assert reporter_mod.default_send({}) == SENT
