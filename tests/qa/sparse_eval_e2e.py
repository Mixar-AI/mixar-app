# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare disposable full, sparse and verified background processes.

Mixar --background --factory-startup --python-exit-code 1 --python tests/qa/sparse_eval_e2e.py -- --objects 30000
python3 tests/qa/sparse_eval_e2e.py --binary /path/to/Mixar --objects 30000 --rounds 5
"""

import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import random
import runpy
import statistics
import sys
import time

DELTA_CASES = {"selection", "active", "untagged", "nested_property", "click_operator"}
MIXED_CASES = {"active_collection", "active_property", "active_second_layer"}


def press_evaluation(lines, kind):
    # Count executed owners over all refreshes, including deferred work.
    counts = []
    for line in lines:
        if "MIXAR_DEG_EVAL evaluated_ids=" in line:
            counts.append(int(line.split("evaluated_ids=")[1].split()[0]))
        if "MIXAR_DEG_EVAL " in line:
            assert "result=mismatch" not in line and "result=invalid" not in line, line
    if kind == "noop":
        assert all(count == 0 for count in counts), (kind, counts)
        return 0
    limit = {"material": 32, "move": 72, "selection": 16, "active": 12,
             "owned": 12, "property": 24, "fresh": 24, "batch": 96, "reader": 96}[kind]
    assert counts and 0 < sum(counts) <= limit, (kind, counts)
    return sum(counts)


def compare(reference, actual):
    if not reference or len(reference) != len(actual):
        raise AssertionError(f"checkpoint count {len(reference)} vs {len(actual)}")
    for i, (left, right) in enumerate(zip(reference, actual)):
        if left != right:
            raise AssertionError(f"checkpoint {i} differs\nfull {left}\ntest {right}")


def parse(lines, mode):
    rows, times, stages = [], collections.defaultdict(list), set()
    totals = collections.defaultdict(list)
    expected = "full" if mode == "full" else "sparse"
    saw_path = False
    fused = False
    scenes = collections.defaultdict(list)
    delta = set()
    checked = collections.Counter()
    scene_paths = collections.defaultdict(collections.Counter)
    kind = None
    ms = 0.0
    completed = False
    for line in lines:
        if line.startswith("EVAL_BEGIN "):
            kind = line.split()[1]
            prior = len(scenes[kind])
            ms = 0.0
        if "MIXAR_DEG_EVAL " in line:
            fields = dict(token.split("=", 1) for token in line.split("MIXAR_DEG_EVAL ")[1].split()
                          if "=" in token)
            if fields.get("result") in {"invalid", "mismatch"}:
                raise AssertionError(line)
            if fields.get("fused") == "1" and int(fields.get("remapped", 0)) > 0:
                fused = True
            if kind and fields.get("result") == "ok":
                stages.add(fields["stage"])
                if fields["stage"] == "scene":
                    checked[kind] += 1
            if kind and "scene" in fields:
                scenes[kind].append(float(fields["scene_ms"]))
                scene_paths[kind][fields["scene"]] += 1
                if fields["scene"] == "delta":
                    delta.add(kind)
            if kind and "path" in fields:
                assert fields["path"] == expected, line
                saw_path = True
            if kind:
                ms += sum(float(fields.get(key, 0)) for key in ("flush_ms", "eval_ms", "clear_ms"))
        if line.startswith("EVAL_END"):
            assert kind
            if kind in DELTA_CASES | MIXED_CASES:
                if len(scenes[kind]) == prior or (mode == "verify" and checked[kind] != len(scenes[kind])):
                    raise AssertionError(f"missing scene comparison for {kind}")
                if mode != "full" and kind in DELTA_CASES and set(scene_paths[kind]) != {"delta"}:
                    raise AssertionError(f"expected delta for {kind}, got {scene_paths[kind]}")
            totals[kind].append(ms)
            kind = None
        if line.startswith("EVAL_SAMPLE "):
            record = json.loads(line[len("EVAL_SAMPLE "):])
            times[record["kind"]].append(record.pop("ms"))
            rows.append(record)
        if line.startswith("EVAL_DONE"):
            completed = True
    if not completed or not saw_path or len(rows) != sum(map(len, totals.values())):
        raise AssertionError(f"incomplete native {expected} replay")
    if mode == "verify" and not {"flush", "0", "1", "2"} <= stages:
        raise AssertionError(f"missing native verification stages {stages}")
    required = {"undo", "duplicate", "delete", "frame", "second_scene", "second_layer",
                "selection", "active", "exclude", "include", "local_enter", "local_exit", "third_layer"}
    if not (required | DELTA_CASES | MIXED_CASES) <= times.keys():
        raise AssertionError(f"incomplete replay {list(times)}")
    if mode == "verify" and not fused:
        raise AssertionError("missing verified ordered remap and fused base filtering")
    if mode == "full" and delta:
        raise AssertionError("in-place update on forced full path")
    for event in ("selection", "active", "duplicate", "delete", "add", "delete_linked"):
        if scenes[event]:
            print(f"{mode} {event} scene={dict(scene_paths[event])} "
                  f"median_ms={statistics.median(scenes[event]):.4f}")
    return rows, times, totals


def run(args):
    from qa_child import captured
    reference = None
    window_reference = None
    for mode in ("full", "sparse", "verify"):
        env = dict(os.environ, MIXAR_DEG_EVAL_FULL=str(int(mode == "full")),
                   MIXAR_DEG_EVAL_VERIFY=str(int(mode == "verify")), MIXAR_DEG_EVAL_TRACE="1")
        cmd = [args.binary, "--background", "--factory-startup", "--python-exit-code", "1",
               "--python", str(Path(__file__).resolve()), "--", "--child", mode,
               "--objects", str(args.objects), "--rounds", str(args.rounds), "--seed", str(args.seed)]
        result = captured(cmd, env, mode)
        if result.returncode or "EVAL_DONE" not in result.stdout:
            raise RuntimeError(result.stdout[-5000:])
        rows, times, totals = parse(result.stdout.splitlines(), mode)
        if reference is None:
            reference = rows
        else:
            compare(reference, rows)
        print(mode, len(rows), "checkpoints, median milliseconds", flush=True)
        for kind, samples in sorted(times.items()):
            print(f"  {kind:20} n={len(samples):3d} wall={statistics.median(samples):9.3f} "
                  f"native={statistics.median(totals[kind]):9.3f}")
        if args.windowed:
            command = [args.binary, "--factory-startup", "--python-exit-code", "1",
                       "--python", str(Path(__file__).resolve()), "--", "--window-child"]
            gui = captured(command, env, mode + "-window", timeout=240)
            for line in gui.stdout.splitlines():
                if "MIXAR_DEG_EVAL" in line and ("result=mismatch" in line or "result=invalid" in line):
                    raise AssertionError(line)
            if gui.returncode or "WINDOW_DONE" not in gui.stdout:
                raise RuntimeError(gui.stdout[-5000:])
            samples = [json.loads(line.split(" ", 1)[1]) for line in gui.stdout.splitlines()
                       if line.startswith("WINDOW_SAMPLE ")]
            assert len(samples) == 15
            if window_reference is None:
                window_reference = samples
            else:
                compare(window_reference, samples)
    print("PASS all evaluated snapshots match forced full")


def replay(args):
    import bpy

    assert bpy.app.background
    ctx, data = bpy.context, bpy.data
    rng = random.Random(args.seed)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = ctx.scene
    first = ctx.view_layer
    group = data.collections.new("Subset")
    scene.collection.children.link(group)
    mesh = data.meshes.new("Triangle")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.update()
    names = [f"Probe_{i:06d}" for i in range(args.objects)]
    for i, name in enumerate(names):
        ob = data.objects.new(name, mesh.copy() if i < 10 else mesh)
        ob.location.x = i % 103
        (group if i in (6, 7) else scene.collection).objects.link(ob)
    first.update()

    def obj(i):
        return data.objects[names[i]]

    def rounded(seq):
        return [round(float(v), 5) or 0.0 for v in seq]

    def snapshot():
        # Read outside the timed interval. Use graph order independent hashes and include
        # topology and all evaluated vertices, even if multiple originals share a mesh.
        dg = ctx.evaluated_depsgraph_get()
        assert dg.scene.name == ctx.scene.name and dg.view_layer.name == ctx.view_layer.name
        layer = dg.view_layer_eval
        assert layer.name == ctx.view_layer.name
        selected = sorted(ob.name for ob in layer.objects.selected)
        active = layer.objects.active
        active_name = active.name if active else None
        digest = hashlib.sha256()
        # Fetch the current area again because undo can replace RNA handles.
        viewport = next(a.spaces.active for a in ctx.window.screen.areas if a.type == "VIEW_3D")
        for base_object in layer.objects:
            base = [base_object.name, base_object.hide_get(view_layer=layer)]
            if viewport.local_view:
                base.append(base_object.local_view_get(viewport))
            digest.update(json.dumps(base).encode())
        count = 0
        for ob in sorted(dg.objects, key=lambda x: x.name):
            if ob.type != 'MESH':
                continue
            m = ob.data
            if ob.name == names[8]:
                digest.update(json.dumps([rounded(v.undeformed_co) for v in m.vertices]).encode())
            row = [ob.name, ob.original.mode, ob.original.visible_get(view_layer=ctx.view_layer), ob.hide_viewport,
                   rounded(v for line in ob.matrix_world for v in line), rounded(ob.color),
                   [rounded(v.co) for v in m.vertices], [list(p.vertices) for p in m.polygons],
                   [list(e.vertices) for e in m.edges]]
            digest.update(json.dumps(row, separators=(",", ":"), allow_nan=False).encode())
            count += 1
        assert count
        return dict(scene=ctx.scene.name, layer=ctx.view_layer.name, frame=ctx.scene.frame_current,
                    objects=count, digest=digest.hexdigest(), selected=selected, active=active_name)

    def action(kind, edit):
        events = []

        def pre(s):
            events.append(["pre", s.name])

        def post(s, graph):
            updates = [[u.id.id_type, u.id.name, u.is_updated_transform, u.is_updated_geometry,
                        u.is_updated_shading] for u in graph.updates]
            events.append(["post", s.name, graph.id_type_updated("SCENE"),
                           graph.id_type_updated("OBJECT"), updates])

        observe = kind in DELTA_CASES | MIXED_CASES
        handlers = bpy.app.handlers
        if observe:
            handlers.depsgraph_update_pre.append(pre)
            handlers.depsgraph_update_post.append(post)
        print("EVAL_BEGIN", kind, flush=True)
        start = time.perf_counter_ns()
        try:
            edit()
            ctx.view_layer.update()
        finally:
            if observe:
                handlers.depsgraph_update_pre.remove(pre)
                handlers.depsgraph_update_post.remove(post)
        ms = (time.perf_counter_ns() - start) / 1e6
        print("EVAL_END", flush=True)
        if observe:
            assert events and [e[0] for e in events] == ["pre", "post"] * (len(events) // 2), events
        record = dict(kind=kind, ms=ms, events=events, **snapshot())
        print("EVAL_SAMPLE", json.dumps(record), flush=True)

    def duplicate():
        other = obj(0).copy()
        other.data = obj(0).data.copy()
        other.name = "Duplicate"
        scene.collection.objects.link(other)

    win = ctx.window
    area = next(area for area in win.screen.areas if area.type == "VIEW_3D")
    region = next(reg for reg in area.regions if reg.type == "WINDOW")
    space = area.spaces.active

    def select(previous, current):
        if previous is not None:
            obj(previous).select_set(False)
        obj(current).select_set(True)

    def toggle_local():
        with ctx.temp_override(window=win, area=area, region=region):
            assert bpy.ops.view3d.localview(frame_selected=False) == {"FINISHED"}

    previous = None
    for i in range(args.rounds + 1):
        current = (i + 1) % args.objects
        action("selection", lambda: select(previous, current))
        action("active", lambda: setattr(first.objects, "active", obj(current)))
        evaluated = ctx.evaluated_depsgraph_get().view_layer_eval
        assert evaluated.objects.active.name == names[current]
        assert [o.name for o in evaluated.objects.selected] == [names[current]]
        previous = current
    action("clear_active", lambda: setattr(first.objects, "active", None))
    action("local_enter", toggle_local)
    assert space.local_view
    extra = obj(0 if previous else 1)
    action("local_include", lambda: extra.local_view_set(space, True))
    assert extra.local_view_get(space)
    action("local_remove", lambda: extra.local_view_set(space, False))
    assert not extra.local_view_get(space)
    action("local_exit", toggle_local)
    assert not space.local_view

    def mixed():
        obj(2).select_set(True)
        first.objects.active = obj(2)
        obj(3).hide_set(True)
        obj(4).location.y += 1

    action("mixed_selection", mixed)
    action("mixed_show", lambda: obj(3).hide_set(False))
    subset = first.layer_collection.children[group.name]
    action("exclude", lambda: setattr(subset, "exclude", True))
    assert first.objects.get(names[6]) is None
    action("include", lambda: setattr(subset, "exclude", False))
    assert first.objects.get(names[6]) is not None

    # Baseline edits before adding animated visibility or secondary graphs.
    for _ in range(args.rounds):
        target = obj(rng.randrange(args.objects))
        action("move", lambda: setattr(target.location, "x", rng.uniform(-5, 5)))
        action("value", lambda: setattr(target, "color", (rng.random(), 0.5, 0.75, 1)))
        action("duplicate", duplicate)
        action("delete", lambda: data.objects.remove(data.objects["Duplicate"], do_unlink=True))
        action("add", lambda: scene.collection.objects.link(data.objects.new("Added", mesh)))
        action("delete_linked", lambda: data.objects.remove(data.objects["Added"], do_unlink=True))

    cases = runpy.run_path(str(Path(__file__).with_name("sparse_eval_cases.py")))
    with ctx.temp_override(window=win, area=area, region=region):
        cases["exercise"](bpy, action, obj, group, space, args.seed)

    def rig():
        obj(1).parent = obj(0)
        obj(2).modifiers.new("Thickness", "SOLIDIFY")
        obj(3).constraints.new("COPY_LOCATION").target = obj(1)
        driver = obj(4).driver_add("location", 1).driver
        var = driver.variables.new()
        var.name = "src"
        var.type = "SINGLE_PROP"
        var.targets[0].id = obj(0)
        var.targets[0].data_path = "location[0]"
        driver.expression = "src * 2"
        for frame, z, hidden in [(1, 0, False), (5, 3, True), (10, 1, False)]:
            obj(5).location.z = z
            obj(5).keyframe_insert(data_path="location", index=2, frame=frame)
            obj(6).hide_viewport = hidden
            obj(6).keyframe_insert(data_path="hide_viewport", frame=frame)
            obj(2).modifiers[0].show_viewport = not hidden
            obj(2).modifiers[0].keyframe_insert(data_path="show_viewport", frame=frame)

    action("rig", rig)
    for i in range(args.rounds):
        action("driver_parent", lambda: setattr(obj(0).location, "x", rng.uniform(-9, 9)))
        action("modifier", lambda: setattr(obj(2).modifiers[0], "thickness", rng.uniform(.1, .9)))
        action("constraint", lambda: setattr(obj(3).constraints[0], "influence", rng.random()))
        action("parent", lambda: setattr(obj(1), "parent", obj(0 if i % 2 else 5)))
        action("mesh", lambda: setattr(obj(2).data.vertices[0].co, "y", rng.random()))
        action("hide", lambda: obj(7).hide_set(True))
        action("show", lambda: obj(7).hide_set(False))
        action("collection_hide", lambda: setattr(group, "hide_viewport", True))
        action("hidden_move", lambda: setattr(obj(7).location, "y", rng.uniform(1, 9)))
        action("collection_show", lambda: setattr(group, "hide_viewport", False))
        for frame in (1, 5, rng.randint(6, 9), 10):
            action("frame", lambda: scene.frame_set(frame))

    # A post handler forces the recalc backup and second pass.
    calls = []

    def post(s, graph):
        if s == scene and not calls:
            calls.append(sorted(u.id.name for u in graph.updates))
            obj(8).location.x += 1

    bpy.app.handlers.depsgraph_update_post.append(post)
    try:
        action("post_handler", lambda: setattr(obj(9).location, "z", 4))
        assert calls and names[9] in calls[0], calls
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(post)

    second = scene.view_layers.new("Secondary")
    second.layer_collection.children[group.name].exclude = True
    first.update()

    def active_second_layer():
        first.objects.active = obj(1)
        second.objects.active = obj(3)
        second["other_probe"] = 73

    action("active_second_layer", active_second_layer)
    dg = ctx.evaluated_depsgraph_get()
    assert dg.view_layer_eval.objects.active.name == names[1]
    assert dg.scene_eval.view_layers[second.name]["other_probe"] == 73
    third = scene.view_layers.new("Third")
    other = data.scenes.new("Other")
    other.collection.objects.link(obj(0))
    for _ in range(args.rounds):
        action("second_layer", lambda: setattr(win, "view_layer", second))
        assert ctx.view_layer == second
        action("second_select", lambda: obj(8).select_set(True, view_layer=second))
        action("second_active", lambda: setattr(second.objects, "active", obj(8)))
        action("third_layer", lambda: setattr(win, "view_layer", third))
        assert ctx.view_layer == third
        action("third_hide", lambda: obj(7).hide_set(True, view_layer=third))
        action("third_show", lambda: obj(7).hide_set(False, view_layer=third))
        action("return_second", lambda: setattr(win, "view_layer", second))
        assert ctx.view_layer == second
        action("move_shared", lambda: setattr(obj(0).location, "y", rng.uniform(-3, 3)))
        action("second_scene", lambda: setattr(win, "scene", other))
        assert ctx.scene == other
        # The single-base graph gives the ordered remap an unambiguous match.
        action("other_copy", lambda: other.update_tag())
        action("other_move", lambda: setattr(obj(0).location, "x", rng.uniform(-3, 3)))
        action("home_scene", lambda: setattr(win, "scene", scene))
        action("home_layer", lambda: setattr(win, "view_layer", first))

        assert ctx.scene == scene and ctx.view_layer == first

    # Undo last. Do not retain or reuse RNA handles across the restore.
    wm = ctx.window_manager
    ctx.preferences.edit.use_global_undo = True

    def push(label):
        if getattr(wm, "mixar_per_tab_undo", False) and wm.mixar_undo_push(label, scene=ctx.scene):
            return
        assert bpy.ops.ed.undo_push(message=label) == {"FINISHED"}

    # Background starts without an undo stack. Initialize it before a per-tab push.
    assert bpy.ops.ed.undo_push(message="Initialize stack") == {"FINISHED"}
    push("Before duplicate")
    action("before_undo", duplicate)
    push("After duplicate")
    assert bpy.ops.ed.undo.poll(), "Background undo unavailable"
    action("undo", bpy.ops.ed.undo)
    assert "Duplicate" not in bpy.data.objects
    print("EVAL_DONE", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary")
    parser.add_argument("--windowed", action="store_true",
                        help="Also compare viewport and Outliner gestures in factory windows")
    parser.add_argument("--window-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--objects", type=int, default=128)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--seed", type=int, default=71)
    parser.add_argument("--child", choices=["full", "sparse", "verify"], help=argparse.SUPPRESS)
    argv = sys.argv[1:]
    args = parser.parse_args(argv[argv.index("--")+1:] if "--" in argv else
                             [] if "bpy" in sys.modules else argv)
    if args.objects < 10 or args.rounds < 1:
        parser.error("Use at least 10 objects and one round")
    if args.window_child:
        runpy.run_path(str(Path(__file__).with_name("sparse_eval_window.py")))["start"]()
    elif args.child:
        replay(args)
    else:
        if not args.binary:
            import bpy
            args.binary = bpy.app.binary_path
        run(args)


if __name__ == "__main__":
    main()
