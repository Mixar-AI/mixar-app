# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Isolated Dev profile. Exercise real routing and execution with slow diagnostic storage."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario

START = """
import os, time, threading, tempfile
from mixar.modules.common import scenes_log as log
from mixar.modules.space_mixie_chat.core.session import SessionManager
assert os.environ.get("MIXAR_QA") == "1" and not bpy.data.filepath
assert not SessionManager.has_active_session() and not hasattr(log, 'open')
drv.dispatch_tmp = tempfile.TemporaryDirectory()
drv.dispatch_root = os.environ.get("MIXAR_SCENES_DOSSIER_DIR")
os.environ["MIXAR_SCENES_DOSSIER_DIR"] = drv.dispatch_tmp.name
drv.dispatch_file = os.path.join(drv.dispatch_tmp.name, "qa-dispatch", "events.jsonl")
drv.dispatch_threads = []
drv.dispatch_ticks = []
def slow(path, *args, expected=drv.dispatch_file, checks=drv.dispatch_threads, clock=time,
         threads=threading, main=threading.get_ident(), real=open, **kwargs):
    if path == expected and not checks:
        checks.append(threads.get_ident() != main)
        clock.sleep(.4)
    return real(path, *args, **kwargs)
def beat(ticks=drv.dispatch_ticks, clock=time.monotonic, end=time.monotonic()+10):
    ticks.append(clock())
    return .01 if clock() < end else None
drv.dispatch_beat = beat
bpy.app.timers.register(beat)
log.open = slow
result = True
"""

RUN = """
import sys, time
from types import SimpleNamespace
from mixar.modules.space_mixie_chat.core import main_thread_executor as main, jsonrpc_client
from mixar.modules.space_mixie_chat.core.session import SessionManager
scene = bpy.context.scene
previous = scene.mixie_session_id
original = jsonrpc_client.get_jsonrpc_client
replies = []
def capture(rid, payload, out=replies):
    out.append([rid, payload.get("success")])
    return True
try:
    scene.mixie_session_id = "qa-dispatch"
    SessionManager.set_run(scene, "qa-run", True)
    client = SimpleNamespace(is_connected=True, queue_response=capture)
    jsonrpc_client.get_jsonrpc_client = lambda c=client: c
    # Keep the tool's routing path but avoid the cost of an actual render.
    req = main.ExecutionRequest("qa-rpc", "print(42)", "render_viewport", "qa-dispatch")
    assert not main.lanes.pending() and main.lanes.enqueue(req)
    activity = getattr(bpy.app, "_mixar_agent_activity", None)
    calls = []
    def trace(frame, event, arg, target=activity, events=calls):
        if arg is target and event.startswith("c_"):
            events.append(event)
    previous_profile = sys.getprofile()
    start = time.monotonic()
    try:
        if activity:
            sys.setprofile(trace)
        main._process_one_request()
    finally:
        sys.setprofile(previous_profile)
    elapsed = round((time.monotonic()-start)*1000, 1)
    result = dict(ms=elapsed, replies=replies, timing=req.timing, platform=sys.platform, activity=calls)
finally:
    jsonrpc_client.get_jsonrpc_client = original
    SessionManager.set_run(scene, "", False)
    scene.mixie_session_id = previous
"""

CHECK = """
import json
from pathlib import Path
ticks = drv.dispatch_ticks
rows = [json.loads(l) for l in Path(drv.dispatch_file).read_text().splitlines()]
result = dict(worker=drv.dispatch_threads, events=[r["event"] for r in rows],
              gap_ms=round(max(b-a for a,b in zip(ticks,ticks[1:]))*1000, 1))
"""

STOP = """
import os
from mixar.modules.common import scenes_log as log
del log.open
if drv.dispatch_root is None:
    os.environ.pop("MIXAR_SCENES_DOSSIER_DIR")
else:
    os.environ["MIXAR_SCENES_DOSSIER_DIR"] = drv.dispatch_root
if bpy.app.timers.is_registered(drv.dispatch_beat):
    bpy.app.timers.unregister(drv.dispatch_beat)
drv.dispatch_tmp.cleanup()
result = True
"""


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    qa.step("Delay first session log write by 400 ms", qa.eval, START)
    try:
        qa.wait("len(drv.dispatch_ticks) >= 5", timeout=3)
        stats = qa.step("Dispatch local script and capture reply", qa.eval, RUN)
        assert stats["replies"] == [["qa-rpc", True]], stats
        qa.wait("len(drv.dispatch_ticks) >= 12 and "
                "__import__('os').path.exists(drv.dispatch_file) and "
                "'execution.response_queued' in __import__('pathlib').Path(drv.dispatch_file).read_text()",
                timeout=6)
        stats.update(qa.eval(CHECK))
    finally:
        qa.eval(STOP)
    qa.cmd("snap", path=str(out / "viewport.png"), area="VIEW_3D")
    phases = ["route.pin", "execution.started", "execution.script_finished", "execution.response_queued"]
    assert [e for e in stats["events"] if e in phases] == phases, stats
    assert stats["worker"] == [True] and max(stats["ms"], stats["gap_ms"]) < 250, stats
    if stats["platform"] == "darwin":
        assert stats["activity"] == ["c_call", "c_return"], stats
        qa.step("Check native exception propagation and next callback", qa.eval, ACTIVITY)
    assert {"dequeue_ms", "admission_ms", "route_ms", "prepare_ms"} <= stats["timing"].keys()
    return stats


ACTIVITY = """
import threading
activity = bpy.app._mixar_agent_activity
def fail():
    raise ValueError("qa-activity")
try:
    activity(fail)
except ValueError as exc:
    assert str(exc) == "qa-activity"
else:
    raise AssertionError("callback exception was lost")
assert activity(threading.get_ident) == threading.get_ident()
result = True
"""


if __name__ == "__main__":
    run_scenario("agent_dispatch_stall_e2e", run)
