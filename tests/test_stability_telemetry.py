# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Freeze, unclean-exit, file-load and render telemetry: what counts, what is sent, what never is."""

import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest

from mixar.modules.common.analytics import recovery_events, stability_events
from mixar.modules.common.crash_reports.core import context as crash_context
from mixar.modules.common.crash_reports.core import freezes
from mixar.modules.common.crash_reports.core.store import Store
from mixar.modules.common.utils import stall_log

ROOT = Path(__file__).resolve().parents[1]
PID, OTHER = 4242, 5151
CONTEXT = {"file_size_mb": 1603, "file_size_band": ">1000 MB", "object_count": 10168, "viewport": "RENDERED",
           "render_engine": "CYCLES", "gpu_vendor": "NVIDIA Corporation", "ram_gb": 32,
           "agent_session_id": "private-chat"}
EXECUTOR = "mixar.modules.space_mixie_chat.core.main_thread_executor._tick"


def record(it, ms, *, pid=PID, top=(), phases=(0, 0, 1, 0), t="2026-12-22T10:00:00Z"):
    return {"t": t, "up": 60.0, "pid": pid, "seq": it, "it": it, "ms": ms, "ph": list(phases), "job": 1,
            "scopes": len(top), "top": [{"k": k, "n": n, "ms": ms, "d": d} for d, (k, n) in enumerate(top)], "n": {}}


def freeze(it, awake_ms, *, pid=PID, scopes=(), t="2026-12-22T10:00:00Z"):
    return {"t": t, "kind": "freeze", "pid": pid, "it": it, "awake_ms": awake_ms, "phase": 2,
            "scopes": [{"k": k, "n": n, "d": d} for d, (k, n) in enumerate(scopes)]}


def stack(it, *frames, pid=PID, t="2026-12-22T10:00:00Z"):
    return {"t": t, "kind": "py_stack", "pid": pid, "it": it, "stalled_ms": 600, "repeat": False,
            "stack": list(frames)}


def append(path, *rows):
    with open(path, "a", encoding="utf-8") as handle:
        handle.writelines(json.dumps(row) + "\n" for row in rows)


@pytest.fixture
def sent(monkeypatch):
    events = []
    monkeypatch.setattr(stability_events, "capture", lambda event, props=None, **kw: events.append((event, props)))
    return events


@pytest.fixture
def monitor(tmp_path):
    return freezes.FreezeMonitor(str(tmp_path / "stalls.jsonl"), PID)


def test_a_freeze_is_sent_once_with_its_cause_and_the_file_it_happened_on(monitor, sent):
    crumbs = (("timer", EXECUTOR), ("op", "wm.save_as_mainfile"))
    append(monitor.path, freeze(7, 2000, scopes=crumbs), stack(7, "mixar/modules/space_mixie_chat/core/executor.py:88 execute"))
    monitor.poll(CONTEXT)
    assert sent == []                                       # still frozen: nothing to say yet
    append(monitor.path, freeze(7, 5000, scopes=crumbs), record(7, 7400, top=crumbs))
    monitor.poll(CONTEXT)
    monitor.poll(CONTEXT)
    (event, props), = sent
    assert event == "app.stall"
    assert props == {
        "outcome": "recovered", "duration_ms": 7400, "duration_is_minimum": False,
        "cause": "op:wm.save_as_mainfile", "phase": "notifiers", "agent_script": True, "job_running": True,
        "uptime_s": 60, "python_function": "mixar/modules/space_mixie_chat/core/executor.py execute",
        "python_line": 88, "file_size_mb": 1603, "file_size_band": ">1000 MB", "object_count": 10168,
        "viewport": "RENDERED", "render_engine": "CYCLES", "gpu_vendor": "NVIDIA Corporation", "ram_gb": 32}


def test_short_stalls_are_only_counted(monitor, sent):
    append(monitor.path, record(1, 150), record(2, 1200), freeze(3, 2000), record(3, 2600))
    monitor.poll({})
    assert len(sent) == 1
    assert monitor.totals() == {"stalls_100ms": 3, "stalls_1s": 2, "stalls_2s": 1, "frozen_ms": 3950,
                                "longest_stall_ms": 2600}


def test_a_laptop_that_slept_is_not_a_freeze(monitor, sent):
    eight_hours = 8 * 3600 * 1000
    append(monitor.path, record(1, eight_hours))
    monitor.poll({})
    assert sent == [] and monitor.totals()["frozen_ms"] == 0
    # It froze for a moment, then the lid was closed: only the time awake counts.
    append(monitor.path, freeze(2, 2000), record(2, eight_hours))
    monitor.poll({})
    assert sent[0][1]["duration_ms"] == 2000 and sent[0][1]["duration_is_minimum"] is True


def test_dragging_the_window_is_not_a_freeze(monitor, sent):
    append(monitor.path, freeze(4, 5000), record(4, 9000, phases=(9000, 0, 0, 0), top=()))
    # The same phase with our own work inside it is ours: a resize redraw that took 3 s.
    append(monitor.path, freeze(5, 2000), record(5, 3000, phases=(3000, 0, 0, 0), top=(("draw", "VIEW_3D/WINDOW"),)))
    monitor.poll({})
    assert [props["cause"] for _, props in sent] == ["draw:VIEW_3D/WINDOW"]
    assert monitor.totals()["frozen_ms"] == 3000


def test_two_mixar_windows_share_the_log_but_not_the_freezes(monitor, sent):
    append(monitor.path, freeze(9, 2000, pid=OTHER), record(9, 3000, pid=OTHER))
    monitor.poll({})
    assert sent == [] and monitor.totals()["stalls_100ms"] == 0


def test_the_monitor_survives_rotation_torn_lines_and_old_history(tmp_path, sent):
    path = tmp_path / "stalls.jsonl"
    append(path, freeze(1, 2000), record(1, 9000))          # before this session: never re-sent
    monitor = freezes.FreezeMonitor(str(path), PID)
    append(path, freeze(2, 2000))
    path.rename(tmp_path / "stalls.jsonl.1")
    append(path, record(2, 2500))
    with open(path, "a", encoding="utf-8") as handle:
        handle.write('{"t":"x","pid":4242,"it":3,"ms":40')  # the native side is mid-write
    monitor.poll({})
    assert [props["duration_ms"] for _, props in sent] == [2500]
    with open(path, "a", encoding="utf-8") as handle:
        handle.write('0}\n')
    monitor.poll({})
    assert monitor.totals()["stalls_100ms"] == 2


def test_events_per_session_are_capped_and_totals_are_not(monitor, sent):
    for it in range(1, 31):
        append(monitor.path, freeze(it, 2000), record(it, 2100))
    monitor.poll({})
    assert len(sent) == freezes.MAX_STALL_EVENTS and monitor.totals()["stalls_2s"] == 30


# --- sessions that never quit --------------------------------------------------

def session(pid=OTHER, app_session="aaaaaaaa-1111", started=1797933600.0):
    return {"pid": pid, "started_at": started, "updated_at": started + 90, "stalls": {"stalls_2s": 3, "frozen_ms": 9000},
            "context": {**CONTEXT, "app_session_id": app_session, "app_version": "4.5.15"}}


def ended(tmp_path, rows, sessions, *, crashed=(), alive=()):
    log = tmp_path / "stalls.jsonl"
    append(log, *rows)
    store = Store(str(tmp_path / "state"))
    return lambda: freezes.report_ended_sessions(
        sessions, log_path=str(log), crashed_ids=set(crashed), store=store, pid_alive=lambda pid: pid in alive)


def test_a_force_quit_freeze_is_reported_by_the_next_launch_once(tmp_path, sent):
    rows = [record(40, 300, pid=OTHER), freeze(41, 2000, pid=OTHER, scopes=(("timer", EXECUTOR),)),
            freeze(41, 180000, pid=OTHER, scopes=(("timer", EXECUTOR),))]
    report = ended(tmp_path, rows, [session()])
    assert (report(), report()) == (1, 0)
    (stall, stall_props), (leave, leave_props) = sent
    assert (stall, leave) == ("app.stall", "app.unclean_exit")
    assert stall_props["outcome"] == "killed" and stall_props["agent_script"] is True
    assert stall_props["duration_ms"] == 180000 and stall_props["duration_is_minimum"] is True
    assert stall_props["cause"] == f"timer:{EXECUTOR}" and stall_props["crashed_app_session_id"] == "aaaaaaaa-1111"
    assert leave_props["exit_cause"] == "freeze" and leave_props["seconds_to_last_sign"] == 90
    assert leave_props["stalls_2s"] == 3 and leave_props["file_size_mb"] == 1603
    assert "private-chat" not in repr(sent)


@pytest.mark.parametrize("rows, crashed, cause", [
    ([freeze(41, 5000, pid=OTHER), record(41, 6000, pid=OTHER)], (), "unknown"),    # it came back
    ([freeze(41, 5000, pid=OTHER)], ("aaaaaaaa-1111",), "crash"),
    ([], (), "unknown"),
    ([freeze(41, 5000, pid=OTHER, t="2025-01-01T00:00:00Z")], (), "unknown"),        # an older process with this pid
])
def test_exit_causes(tmp_path, sent, rows, crashed, cause):
    ended(tmp_path, rows, [session()], crashed=crashed)()
    assert sent[-1][1]["exit_cause"] == cause


def test_a_second_window_that_is_still_open_is_not_an_exit(tmp_path, sent):
    assert ended(tmp_path, [freeze(1, 5000, pid=OTHER)], [session()], alive=(OTHER,))() == 0
    assert sent == []


def test_the_reporter_reads_exits_after_the_crash_files_that_explain_them(tmp_path, sent, monkeypatch):
    """Two earlier sessions, one with a crash log: one tick reports both causes, once."""
    from mixar.modules.common.crash_reports.core.reporter import SENT, Reporter
    from mixar.modules.session_recovery import liveness
    monkeypatch.setattr(liveness, "pid_alive", lambda pid: False)
    temp, log, now = tmp_path / "T", tmp_path / "stalls.jsonl", time.time()
    temp.mkdir()
    shutil.copy(ROOT / "tests/crash_reports/fixtures/macos_render.crashlog", temp / "mixar.crash.txt")
    os.utime(temp / "mixar.crash.txt", (now - 5000, now - 5000))
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 900))
    append(log, freeze(8, 60000, pid=OTHER, t=stamp))
    state = Store(str(tmp_path / "state"))
    state.write_session(777, {**session(777, "crashed-session", now - 5100), "updated_at": now - 5010})
    state.write_session(OTHER, {**session(OTHER, "frozen-session", now - 1000), "updated_at": now - 905})
    reporter = Reporter(state_dir=str(tmp_path / "state"), temp_dirs=[str(temp)], static={"platform": "darwin"},
                        own_pid=PID, gate=lambda: True, send=lambda payload: SENT, device_id=lambda: "0" * 32,
                        stall_log_path=str(log))
    reporter.heartbeat({"app_version": "4.5.16"})
    reporter.tick()
    reporter.tick()
    exits = {props["crashed_app_session_id"]: props["exit_cause"] for event, props in sent if event == "app.unclean_exit"}
    assert exits == {"crashed-session": "crash", "frozen-session": "freeze"}
    assert [event for event, _ in sent].count("app.stall") == 1


@pytest.mark.parametrize("windows", [False, True])
def test_a_login_stored_after_the_relaunch_does_not_lose_the_exit_events(monkeypatch, windows):
    """The restore offer is captured signed out; the events right after the sign-in must still go."""
    import queue
    import sys

    from mixar.modules.auth.core import auth
    from mixar.modules.common.utils import credential_store
    import mixar.modules.common.analytics.capture  # noqa: F401 - the package exports a function of that name
    capture_module = sys.modules["mixar.modules.common.analytics.capture"]
    store, events = {}, queue.Queue()
    monkeypatch.setattr(auth, "_is_windows", windows)
    monkeypatch.setattr(auth, "WIN_TARGET_NAME_ACCESS", "access", raising=False)
    monkeypatch.setattr(auth, "_win_get_password", lambda target: store.get(target, ""), raising=False)
    monkeypatch.setattr(auth, "_win_set_password", lambda target, name, value: store.update({target: value}) or True,
                        raising=False)
    monkeypatch.setattr(credential_store, "_read_secret", store.get)
    monkeypatch.setattr(credential_store, "set_secret", lambda name, value: store.update({name: value}) or True)
    for name, value in {"_events": events, "_auth_cache": None, "_suppressed": False, "_shutdown": False,
                        "_ensure_worker": lambda: None, "_is_guest": lambda: False,
                        "is_enabled": lambda: True}.items():
        monkeypatch.setattr(capture_module, name, value)
    capture_module.capture("session_recovery.offered")
    assert events.empty()
    assert auth.store_access_token("token")
    capture_module.capture("app.unclean_exit")
    assert events.get_nowait()["event"] == "app.unclean_exit"


# --- privacy ---------------------------------------------------------------------

@pytest.mark.parametrize("kind, name, shown", [
    ("op", "wm.save_as_mainfile", "op:wm.save_as_mainfile"),
    ("draw", "VIEW_3D/WINDOW", "draw:VIEW_3D/WINDOW"),
    ("timer", "mixar.modules.x.core.y.tick", "timer:mixar.modules.x.core.y.tick"),
    ("handler", "load_post:mixar.modules.x.on_load", "handler:load_post:mixar.modules.x.on_load"),
    ("handler", "save_pre:client_secret.on_save", "handler:save_pre:third_party"),
    ("timer", "bl_ext.user_default.client_secret.tick", "timer:third_party"),
    ("depsgraph", "Corvette Secret Scene", "depsgraph"),
    ("window", "Client Layout", "window"),
    ("screen_refresh", "Client Layout", "screen_refresh"),
    ("op", "/Users/jane/secret.py", "op"),
    ("something new", "x", "?"),
])
def test_only_names_from_code_leave_the_machine(kind, name, shown):
    assert stability_events.safe_cause(kind, name) == shown


def test_a_users_own_script_is_never_named(sent):
    stacks = [stack(1, "mixar/modules/x/runner.py:10 run", "client_secret.py:4 explode")]
    stability_events.capture_stall({"outcome": "recovered", "duration_ms": 3000, "cause_kind": "timer",
                                    "cause_name": "client_secret.tick", "stacks": stacks}, {})
    assert "client_secret" not in repr(sent)
    assert sent[0][1]["python_function"] == "mixar/modules/x/runner.py run"


def test_events_fit_the_wire_schema(tmp_path, sent):
    """32 properties per event, primitives only (client MAX_PROPERTIES, backend TelemetryEvent)."""
    from mixar.modules.common.analytics import capture as _function  # noqa: F401 - the function, not the module
    from mixar.modules.common.analytics.capture import _common_properties, _primitive_properties
    full = session()
    full["context"].update({key: "x" for key in stability_events._WORK_KEYS})
    full["stalls"] = {key: 1 for key in stability_events._TOTAL_KEYS}
    ended(tmp_path, [freeze(41, 5000, pid=OTHER, scopes=(("op", "wm.x"),)), stack(41, "mixar/a.py:1 f", pid=OTHER)],
          [full])()
    machine = {key: "x" for key in stability_events._MACHINE_KEYS}
    sent.append(("app.session_started", {"method": "x", "refreshed": True, "seconds_to_ready": 1, **machine}))
    common = {**_common_properties(), "instance_id": "i", "session_id": "s"}
    for event, props in sent:
        merged = {**common, **props}
        assert len(merged) <= 32, (event, len(merged))
        assert _primitive_properties(merged) == merged, event


def test_load_and_render_events_send_the_allowlist_only(sent):
    facts = {"file_size_mb": 1603, "file_kind": "blend", "polygons_k": 90000, "name": "Corvette", "path": "/x"}
    stability_events.capture_scene_loaded(facts, outcome="loaded", source="user", load_ms=8123.4)
    stability_events.capture_render_finished(
        {"outcome": "completed", "seconds": 61.2, "render_engine": "CYCLES", "started": 1.0, "frames": 1,
         "output": "/secret"}, CONTEXT)
    assert sent[0] == ("scene.loaded", {"outcome": "loaded", "source": "user", "load_ms": 8123, "file_size_mb": 1603,
                                        "file_kind": "blend", "polygons_k": 90000})
    assert sent[1][0] == "render.finished"
    assert set(sent[1][1]) == {"outcome", "seconds", "render_engine", "file_size_mb", "file_size_band",
                               "object_count", "ram_gb", "gpu_vendor"}


@pytest.mark.parametrize("size, band", [(0, "<50 MB"), (50, "50-200 MB"), (386, "200-500 MB"),
                                        (999, "500-1000 MB"), (1603, ">1000 MB"), (None, None)])
def test_size_bands(size, band):
    assert stability_events.size_band(size) == band


@pytest.mark.parametrize("error, cause", [
    ("Error: Cannot open file /Users/x/a.mixar for writing: No space left on device", "no_space"),
    ("Error: Cannot open file C:\\x: Permission denied", "no_permission"),
    ("Cannot open file X: No such file or directory", "missing_folder"),
    ("Operator bpy.ops.wm.save_auto_save.poll() failed, context is incorrect", "wrong_context"),
    ("something else about /Users/jane", "other"),
])
def test_a_failed_save_point_says_why_without_the_path(error, cause):
    assert recovery_events.write_failure_cause(error) == cause


# --- wiring ------------------------------------------------------------------------

def test_crash_context_carries_the_session_id():
    """``from ...analytics import capture`` gives the function of that name, so this was always
    missing and no crash could be matched to its session."""
    from mixar.modules.common.analytics.capture import app_session_id
    assert crash_context.app_versions()["app_session_id"] == app_session_id()


def test_marks_match_the_native_watcher():
    native = (ROOT / "src/source/blender/windowmanager/intern/wm_stall_monitor.cc").read_text()
    marks = re.search(r"FREEZE_MARKS_S\[\] = \{([\d, ]+)\}", native).group(1)
    assert tuple(int(mark) for mark in marks.split(",")) == freezes.MARKS_S
    assert "std::thread(freeze_watch_run).detach();" in native
    assert native.count('\\"pid\\":%d') == 2                       # the record and the freeze line
    # The watcher copies under the lock and writes after releasing it: the main thread never waits for a disk.
    body = native[native.index("void write_freeze("):native.index("void freeze_watch_run()")]
    assert body.index("std::scoped_lock lock(g_watch->scopes_mutex);") < body.index("\n  }\n") < body.index("BLI_fopen(")


def test_reader_keeps_freeze_lines_apart_from_records(tmp_path):
    path = tmp_path / "s.jsonl"
    append(path, freeze(1, 2000), record(1, 2500), record(1, 300, pid=OTHER), stack(1, "mixar/a.py:1 f"))
    records = stall_log.read_stalls(str(path))
    assert [r["ms"] for r in records] == [2500, 300]
    assert stall_log.python_frame(records[0]) == "mixar/a.py:1 f" and "py_stacks" not in records[1]
