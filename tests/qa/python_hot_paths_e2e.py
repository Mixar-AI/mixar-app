#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run in a disposable GUI session with a production-sized file already open.

Set QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT. The temporary fixture is
removed in finally. The reference comparison deliberately runs the old walk,
so exclude this scenario's reference phase from interactive stall statistics.
"""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario


PROBE = '''
import bpy, os, sys, time
from collections import Counter
from mixar.modules.operation_history.core import capture_snapshot, scene_diff
from mixar.modules.space_mixie_chat.core import executor, sandbox_topology
from mixar.modules.common.agent_execution.scene_cost import scene_geometry_cost
assert os.environ.get("MIXAR_QA") == "1"
scene = drv.main_window().scene
script = executor.ScriptExecutor()
timings = {}
def timed(label, fn, *args):
    start = time.perf_counter()
    value = fn(*args)
    timings[label] = round(1000 * (time.perf_counter() - start), 3)
    return value

def reference():
    return scene_diff.snapshot_scene(scene)

def native():
    return capture_snapshot.Baseline(scene, bpy.app.timers._mixar_snapshot)

mesh = bpy.data.meshes.new("QA probe")
obj = bpy.data.objects.new("QA transform", mesh)
scene.collection.objects.link(obj)
try:
    old = timed("reference_before", reference)
    base = timed("history_baseline", native)
    agent = timed("agent_before", script._capture_scene_state)
    sizes = timed("topology_before", sandbox_topology.snapshot_mesh_sizes)
    # No depsgraph flush. Agent reporting and topology guards must see raw writes.
    mesh.from_pydata([(0,0,0), (1,0,0), (0,1,0)], [], [(0,1,2)])
    obj.location.x = 1.0
    assert mesh in sizes[0]("meshes", 0, sizes[1])
    assert not timed("topology_after", sandbox_topology.repair_changed_meshes, sizes)
    after = timed("agent_after", script._capture_scene_state)
    delta = timed("agent_diff", script._detect_changes, agent, after)
    assert obj.name in delta["modified"], delta
    timed("geometry_cost", scene_geometry_cost, scene)
    base.broad = True
    base, report = timed("history_reconcile", base.drain, scene)
    new = timed("reference_after", reference)
    assert report == scene_diff.diff_snapshots(old, new), report
    result = timed("literal_move", script.execute,
                   "bpy.data.objects[%r].location.x += 1" % obj.name, False)
    assert result.success and result.modified_objects == [obj.name], result
    # Exercise the real update iterator, including the evaluated recalc bits.
    layer = drv.main_window().view_layer
    layer.update()
    calls = Counter()
    def monitored(*args):
        calls[args[0]] += 1
        return bpy.app.timers._mixar_snapshot(*args)
    live = capture_snapshot.Baseline(scene, monitored)
    calls.clear()
    # Record handler costs separately from the reference diff. Inclusive timings
    # include profiling overhead. No handler is replaced or invoked twice.
    handlers = bpy.app.handlers.depsgraph_update_post
    codes = {fn.__code__: fn.__module__ + "." + fn.__name__ for fn in handlers
             if hasattr(fn, "__code__") and str(fn.__module__).startswith("mixar.")}
    handler_ms, recalc, decisions = {}, {}, []
    phase = []
    def collect(owner, graph):
        if owner.session_uid == scene.session_uid:
            recalc.setdefault(phase[0], []).append(hex(
                bpy.app.timers._mixar_snapshot("recalc", 0, None, graph.scene_eval)))
            decisions.append(live.note(owner, graph))

    def probe(label, edit, broad=False, move=False):
        phase[:] = [label]
        decisions.clear()
        costs = handler_ms[label] = Counter()
        starts = {}
        def profile(frame, event, arg):
            if event not in ("call", "return"):
                return
            key = codes.get(frame.f_code)
            if key is None:
                return
            if event == "call":
                starts[frame] = time.perf_counter()
            elif frame in starts:
                costs[key] += round(1000 * (time.perf_counter() - starts.pop(frame)), 4)
        previous = sys.getprofile()
        try:
            sys.setprofile(profile)
            edit()
            layer.update()
        finally:
            sys.setprofile(previous)
        info = (label, recalc, decisions, calls)
        assert decisions and any(decisions) == (broad or move), info
        assert live.broad == broad and bool(live.pending) == move, info

    def select_all():
        with bpy.context.temp_override(window=drv.main_window()):
            assert "FINISHED" in bpy.ops.object.select_all("EXEC_DEFAULT", False, action="SELECT")

    initial_active = layer.objects.active
    initial_step = scene.frame_step
    selected = {item.session_uid for item in layer.objects if item.select_get(view_layer=layer)}
    handlers.append(collect)
    try:
        probe("click", lambda: obj.select_set(True, view_layer=layer))
        probe("active", lambda: setattr(layer.objects, "active", obj))
        probe("deselect", lambda: obj.select_set(False, view_layer=layer))
        probe("select_all", select_all)
        assert obj.select_get(view_layer=layer)
        old_move = reference()
        probe("move", lambda: setattr(obj.location, "x", obj.location.x + 1), move=True)
        assert obj.name in live.pending, calls
        live, report = timed("sparse_move", live.drain, scene)
        assert not calls["history"] and not calls["diff"], calls
        assert report == scene_diff.diff_snapshots(old_move, reference())
        sparse_calls = dict(calls)
        probe("hide", lambda: obj.hide_set(True, view_layer=layer), broad=True)
        live, report = live.drain(scene)
        assert report == scene_diff.diff_snapshots(old_move, old_move), report
        probe("frame_step", lambda: setattr(scene, "frame_step", 2 if initial_step == 1 else 1),
              broad=True)
    finally:
        handlers.remove(collect)
        if scene.frame_step != initial_step:
            scene.frame_step = initial_step
        if obj.hide_get(view_layer=layer):
            obj.hide_set(False, view_layer=layer)
        if layer.objects.active != initial_active:
            layer.objects.active = initial_active
        for item in layer.objects:
            wanted = item.session_uid in selected
            if item.select_get(view_layer=layer) != wanted:
                item.select_set(wanted, view_layer=layer)
        layer.update()
    # Removing the last custom property must compare with the static digest.
    obj["qa"] = 42
    before = script._capture_scene_state()
    del obj["qa"]
    assert obj.name in script._detect_changes(before, script._capture_scene_state())["modified"]
    # Exercise native name matching across list insertion, reorder and removal.
    original = obj.name
    previous = script._capture_scene_state()
    obj.name = "ZZ probe renamed"
    temporary = bpy.data.objects.new("AA probe insertion", None)
    try:
        names = {temporary.name, obj.name}
        changed = script._capture_scene_state()
        renamed = script._detect_changes(previous, changed)
        assert set(renamed["created"]) == names and renamed["deleted"] == [original], renamed
    finally:
        bpy.data.objects.remove(temporary, do_unlink=True)
        obj.name = original
    reverted = script._detect_changes(changed, script._capture_scene_state())
    assert set(reverted["deleted"]) == names and reverted["created"] == [original], reverted
    result = dict(ms=timings, objects=len(old["objects"]), detailed=len(base.details),
                  animation_owners=len(agent["animations"]), sparse_calls=sparse_calls,
                  handler_ms=handler_ms, scene_recalc=recalc)
finally:
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)
'''


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    qa.dismiss_splash()
    qa.snap(str(out / "before.png"))
    stats = qa.step("native-reference-and-unflushed-writes", qa.eval, PROBE)
    qa.snap(str(out / "restored.png"))
    return stats


if __name__ == "__main__":
    run_scenario("python_hot_paths_e2e", run)
