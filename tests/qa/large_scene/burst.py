# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Switch active objects, move and push, then walk without yielding to redraw."""
from itertools import islice
import json
import os
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from viewport_walk import ViewportWalk, counts
from undo_capture_boundary_e2e import baseline, walk


def burst():
    assert bpy.app.background and __debug__
    # Include native phase timings and executed ID counts in standalone runs.
    os.environ["MIXAR_DEG_TRACE"] = os.environ["MIXAR_DEG_EVAL_TRACE"] = "1"
    ctx = bpy.context
    ctx.preferences.edit.undo_steps = 40
    ctx.scene.render.engine = 'CYCLES'
    verify = os.getenv("MIXAR_UNDO_GRAPH") == "verify"
    reader = "--reader" in sys.argv
    select = "--select" in sys.argv
    if len(ctx.scene.objects) == 29339:
        from make_scene import verify_production
        verify_production(bpy)
    original = ctx.view_layer.objects.active.name
    bystander = None
    if "--bystander" in sys.argv:
        from mode_walk import enter, graph_guard, switch
        mode = sys.argv[sys.argv.index("--bystander") + 1]
        baseline()
        bystander = enter(mode, (original,))
        check = graph_guard()
        ctx.view_layer.objects.active = bpy.data.objects[original]
        bpy.data.objects[original].select_set(True)
    targets = list(islice((o for o in ctx.view_layer.objects
                           if o.name not in (original, bystander) and o.type == 'MESH' and o.is_editable
                           and o.visible_get() and not o.animation_data), 20))
    assert len(targets) == 20
    names = [original] + [ob.name for ob in targets]
    initial = {ob.name: ob.location.x for ob in targets}
    colors = {ob.name: ob.color[0] for ob in targets}
    baseline()

    def pose():
        return [(bpy.data.objects[n].matrix_world.copy(), bpy.data.objects[n].matrix_local.copy())
                for n in names[1:]]

    poses = [pose()]
    times = {"push": [], "undo": [], "redo": []}
    with ViewportWalk() as viewport:
        begin = perf_counter()
        for i, obj in enumerate(targets):
            print("BEGIN_MOVE", i, flush=True)
            if verify and i == 19:
                before_last = obj.evaluated_get(ctx.evaluated_depsgraph_get()).matrix_world.copy()
            if select:
                ctx.view_layer.objects.active.select_set(False)
                obj.select_set(True)
            ctx.view_layer.objects.active = obj
            obj.location.x += 0.5
            if reader:
                # An object color is outside the in-place transform plan.
                # The same-owner batch reader restores and tags relations.
                obj.color[0] = .25 if colors[obj.name] != .25 else .5
            start = perf_counter()
            assert bpy.ops.ed.undo_push(message=f"Move {i}") == {'FINISHED'}
            times["push"].append((perf_counter() - start) * 1000)
            poses.append(pose())
        assert viewport.posts and all(mode == 'VIEWPORT' and ptr == viewport.pointer
                                      for _, mode, ptr in viewport.posts)
        viewport.posts.clear()
        if bystander:
            check()
        print("BEGIN_WALKS", flush=True)
        for key, op, positions in (("undo", bpy.ops.ed.undo, range(19, -1, -1)),
                                   ("redo", bpy.ops.ed.redo, range(1, 21))):
            print("BEGIN_" + key.upper(), flush=True)
            for i in positions:
                times[key].append(viewport.step(key, i, walk, op))
                if bystander:
                    check()
                    ob = bpy.data.objects[bystander]
                    assert ob.mode == ('SCULPT' if mode == 'DYNTOPO' else mode)
                    if mode == 'DYNTOPO':
                        assert ob.use_dynamic_topology_sculpting
                assert pose() == poses[i], (key, i)
                assert ctx.view_layer.objects.active.name == names[i]
                if select:
                    assert [n for n in names if bpy.data.objects[n].select_get()] == [names[i]]
                for j, name in enumerate(names[1:], 1):
                    if reader:
                        changed = .25 if colors[name] != .25 else .5
                        assert bpy.data.objects[name].color[0] == (changed if j <= i else colors[name])
                    assert bpy.data.objects[name].location.x == initial[name] + .5 * (j <= i), (key, i, name)
        elapsed = perf_counter() - begin
        print("END_WALKS", flush=True)
        # The final explicit read must have no work left.
        pending = counts()
        graph = ctx.evaluated_depsgraph_get()
        consumed = tuple(a - b for a, b in zip(counts(), pending))
        evaluated = []
        for name in names[1:]:
            ob = bpy.data.objects[name].evaluated_get(graph)
            assert ob.location.x == initial[name] + .5
            if reader:
                assert ob.color[0] == bpy.data.objects[name].color[0]
            evaluated.append([list(row) for row in ob.matrix_world])
        print("BURST_EVALUATED", json.dumps(evaluated), flush=True)
        passes, posts = viewport.passes, viewport.posts
        total = tuple(map(sum, zip(*passes)))
        print("HEADLESS_GRAPH", total, "first read", consumed, "posts including reader", len(posts), flush=True)
        if pending:
            assert passes == [(1, int(reader))] * 40, passes
            assert consumed == (0, 0), consumed
        assert graph.as_pointer() == viewport.pointer and len(posts) == 40
        print("HEADLESS_BURST_MS", round(elapsed * 1000, 2), flush=True)
        print("HEADLESS_MEDIAN_MS", {k: round(median(v), 2) for k, v in times.items()}, flush=True)
        if verify:
            from history_refresh import refresh
            refresh("quiet")
            # Undo plus redo ends at the starting pose. Also force an intermediate
            # reader so a stale copy left over from the pushes cannot pass.
            walk(bpy.ops.ed.undo)
            graph = ctx.evaluated_depsgraph_get()
            last = bpy.data.objects[names[-1]].evaluated_get(graph)
            assert last.matrix_world == before_last and last.location.x == initial[last.name]
            refresh("edit")
            walk(bpy.ops.ed.redo)
            graph = ctx.evaluated_depsgraph_get()
            last = bpy.data.objects[names[-1]].evaluated_get(graph)
            assert [list(row) for row in last.matrix_world] == evaluated[-1]
            print("INTERMEDIATE_READER_OK", flush=True)
    if bystander:
        ctx.view_layer.objects.active = bpy.data.objects[bystander]
        switch('OBJECT')
        check()
        print("MODE_GUARD_END", file=sys.stderr, flush=True)


if __name__ == "__main__":
    burst()
