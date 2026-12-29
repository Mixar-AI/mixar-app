# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check when a memfile must observe Main, using the real background writer.

Both schedules use synchronous RNA checkpoints. Only their placement differs.
The late schedule models a pending label until a history read or evaluation ends.
"""

import json
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

import bpy


def push(name):
    # This enters ED_undo_push_memfile without bpy.ops' extra graph updates.
    wm = bpy.context.window_manager
    if not wm.mixar_undo_push(name, scene=bpy.context.scene):
        raise RuntimeError(f"Failed to push {name}")


def steps():
    return json.loads(bpy.context.window_manager.mixar_undo_history)["steps"]


def drive_y(source, target):
    d = target.driver_add("location", 1).driver
    d.type = 'SUM'
    v = d.variables.new()
    v.type = 'SINGLE_PROP'
    v.targets[0].id = source
    v.targets[0].data_path = "location.x"


def baseline():
    bpy.context.window_manager.mixar_per_tab_undo = True
    bpy.context.view_layer.update()
    # Initialize the stack in a background process.
    result = bpy.ops.ed.undo_push(message="Base")
    assert result == {'FINISHED'}, result


def walk(op):
    result = op()
    assert result == {'FINISHED'} and bpy.context.window_manager.mixar_last_undo_restored, result


def replay(case, late):
    result = bpy.ops.wm.read_factory_settings(use_empty=False)
    assert result == {'FINISHED'}, result
    cube = bpy.data.objects["Cube"]
    camera = bpy.data.objects["Camera"]
    camera.location.y = 0
    driver = case == "driver"
    if driver:
        drive_y(cube, camera)
    else:
        cube.modifiers.new("Smooth", 'SUBSURF')
    baseline()

    def state():
        ob = bpy.data.objects["Cube"]
        y = bpy.data.objects["Camera"].location.y if driver else ob.modifiers[0].show_viewport
        return ob.location.x, y, ob.location.z

    cube.location.x = 2
    if case == "before":
        cube.modifiers.foreach_set("show_viewport", [False])
    at_push = state()
    if not late:
        push("Move")
    if driver:
        bpy.context.view_layer.update()
    elif case == "missed":
        # First half of the next edit. Deliberately omit a pre-write barrier.
        cube.modifiers.foreach_set("show_viewport", [False])
    at_flush = state()
    if late:
        push("Move")
    # The history barrier has drained the pending label before the next push.
    assert steps()[0]["name"] == "Move"
    cube.location.z = 3
    end = state()
    push("Next")
    uid = bpy.context.scene.session_uid
    assert [(s["name"], s["type"], s["tab_uid"]) for s in steps()] == [
        (name, "GLOBAL_UNDO", uid) for name in ("Next", "Move", "Base")
    ]
    restored = []

    def record(*_):
        restored.append(state())

    bpy.app.handlers.undo_post.append(record)
    try:
        walk(bpy.ops.ed.undo)
        after_undo = state()
        walk(bpy.ops.ed.redo)
        assert state() == end
        walk(bpy.ops.ed.undo)
        assert state() == after_undo
    finally:
        bpy.app.handlers.undo_post.remove(record)
    expected = at_flush if late else at_push
    assert restored == [expected, expected], (expected, restored)
    assert after_undo == (at_flush if driver else expected)
    print("CAPTURE", case, "late" if late else "immediate", restored, after_undo, flush=True)
    return at_push, at_flush, restored[0], after_undo


def counterexamples():
    assert not bpy.data.filepath
    controls = [replay("before", late) for late in (False, True)]
    assert controls[0] == controls[1]
    a, b = (replay("missed", late) for late in (False, True))
    assert a[1] == b[1] == controls[0][1] == (2, False, 0)
    assert a[3] == (2, True, 0) and b[3] == controls[0][3] == (2, False, 0)
    a, b = (replay("driver", late) for late in (False, True))
    assert a[2] == (2, 0, 0) and b[2] == (2, 2, 0)
    assert a[3] == b[3] == (2, 2, 0)


def value_walks(build):
    ctx = bpy.context
    name = ctx.view_layer.objects.active.name
    other = next(o.name for o in ctx.scene.collection.objects if o.name != name)
    push("Outliner baseline")
    print("BEGIN_VALUES", flush=True)
    for case in ("move", "material", "active", "hide", "show"):
        def state():
            obj = bpy.data.objects[name]
            return (obj.location.x, obj.active_material.diffuse_color[0],
                    ctx.view_layer.objects.active.name, obj.hide_get())

        for _ in range(3):
            before = state()
            obj = bpy.data.objects[name]
            if case == "move":
                obj.location.x += .125
            elif case == "material":
                obj.active_material.diffuse_color[0] *= .99
            elif case == "active":
                ctx.view_layer.objects.active = bpy.data.objects[other if before[2] == name else name]
            else:
                obj.hide_set(case == "hide")
            ctx.view_layer.update()
            after = state()
            assert before != after
            push(case)
            build("outliner_" + case)
            walk(bpy.ops.ed.undo)
            assert state() == before, (case, before, state())
            build("outliner_" + case + "_undo")
            walk(bpy.ops.ed.redo)
            assert state() == after, (case, after, state())
            build("outliner_" + case + "_redo")
            if case in ("active", "hide", "show"):
                walk(bpy.ops.ed.undo)
                build()
        if case == "hide":
            bpy.data.objects[name].hide_set(True)
            ctx.view_layer.update()
            push("hide again")
    bpy.data.objects[name].hide_set(False)
    ctx.view_layer.update()
    print("END_VALUES", json.loads(ctx.window_manager.mixar_outliner_retain_stats), flush=True)


def outliner(times):
    mixed = len(bpy.data.objects) == 29339
    if mixed:
        import outliner_fixture
    screen = bpy.data.screens["Layout"]
    area = next(a for a in screen.areas if a.type == 'OUTLINER')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(screen=screen, area=area, region=region):
        def build(key=None):
            start = perf_counter()
            assert bpy.ops.outliner.mixar_benchmark() == {'FINISHED'}
            if key:
                times.setdefault(key, []).append((perf_counter() - start) * 1000)
        build()
        if mixed:
            outliner_fixture.reallocated(build, push, walk)
            outliner_fixture.populate()
            build()
            assert bpy.ops.outliner.show_hierarchy() == {'FINISHED'}
            assert bpy.ops.outliner.show_one_level(open=True) == {'FINISHED'}
            build()
            value_walks(build)
            outliner_fixture.invalidate(build)
            outliner_fixture.pose_rows(build)
        active = bpy.context.view_layer.objects.active
        for _ in range(10):
            active.location.x += .125
            bpy.context.view_layer.update()
            build("outliner_build")
        collection = active.users_collection[0]
        if active.active_material:
            for _ in range(10):
                active.active_material.diffuse_color[0] *= .99
                bpy.context.view_layer.update()
                build("outliner_value")
        print("BEGIN_LEAVES", flush=True)
        for i in range(10):
            mesh = bpy.data.meshes.new("QA Mesh")
            mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
            obj = bpy.data.objects.new("QA Leaf", mesh)
            collection.objects.link(obj)
            obj.parent = active
            bpy.context.view_layer.update()
            build("outliner_add")
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.context.view_layer.update()
            build("outliner_delete")
            bpy.data.meshes.remove(mesh)
        print("END_LEAVES", flush=True)
        active.name = "QA Renamed"
        build()
        active.data.name = "QA Renamed data"
        build()
        if active.parent:
            active.parent = None
        else:
            active.parent = next(ob for ob in collection.objects if ob != active and not ob.parent)
        bpy.context.view_layer.update()
        build()
        if active.data.materials:
            active.data.materials.clear()
            bpy.context.view_layer.update()
            build()
        print("END_INVALIDATIONS", flush=True)


def measure(writeback, profile=False, material=False):
    # The control mirrors the operator probe. The driver needs a checkpoint
    # before evaluation, so use the tab method for that case.
    sys.path.insert(0, str(Path(__file__).parent / "large_scene"))
    from viewport_walk import ViewportWalk
    assert bpy.data.filepath and len(bpy.data.objects) > 0
    print("HEADLESS_SCENE", dict(objects=len(bpy.data.objects), meshes=len(bpy.data.meshes),
                                 materials=len(bpy.data.materials), collections=len(bpy.data.collections)),
          flush=True)
    if len(bpy.data.objects) == 29339 and len(bpy.data.meshes) == 29272:
        from make_scene import verify_production
        verify_production(bpy)
    source = bpy.context.view_layer.objects.active
    driven = None
    if writeback:
        target = next(o for o in bpy.context.view_layer.objects
                      if o != source and o.type == 'MESH' and o.visible_get() and not o.animation_data)
        drive_y(source, target)
        driven = target.name
    baseline()
    name = source.name
    def socket():
        mat = bpy.data.materials[mat_name]
        return next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs[0]

    if material:
        mat_name = source.active_material.name
    values = [socket().default_value[0] if material else source.location.x]
    times = {k: [] for k in ("push", "owner_map", "update", "undo", "redo")}
    for i in range(45 if profile else 11):
        if material:
            socket().default_value = (0.1 + 0.05 * i, 0.2, 0.3, 1)
            values.append(socket().default_value[0])
        else:
            source.location.x += 0.5
            values.append(source.location.x)
        if writeback:
            assert target.location.y == values[-2]
        print("BEGIN_MOVE", i, flush=True)
        start = perf_counter()
        if writeback:
            push("Move")
        else:
            result = bpy.ops.ed.undo_push(message="Material" if material else "Move")
            assert result == {'FINISHED'}, result
        captured = perf_counter()
        bpy.context.view_layer.update()
        evaluated = perf_counter()
        if writeback:
            assert target.location.y == values[-1]
        if i:
            times["push"].append((captured - start) * 1000)
            times["update"].append((evaluated - captured) * 1000)
            times["owner_map"].append(steps()[0]["owner_map_ms"])

    if profile:
        return
    observed = []

    def post(*_):
        observed.append(bpy.data.objects[driven].location.y)

    print("BEGIN_WALKS", flush=True)
    with ViewportWalk() as viewport:
        for key, op, positions, handlers in (
            ("undo", bpy.ops.ed.undo, range(10, 0, -1), bpy.app.handlers.undo_post),
            ("redo", bpy.ops.ed.redo, range(2, 12), bpy.app.handlers.redo_post),
        ):
            print("BEGIN_" + key.upper(), flush=True)
            if writeback:
                handlers.append(post)
            try:
                for i in positions:
                    times[key].append(viewport.step(key, i, walk, op))
                    x = socket().default_value[0] if material else bpy.data.objects[name].location.x
                    assert x == values[i]
                    if writeback:
                        assert observed.pop() == values[i - 1]
                        assert bpy.data.objects[driven].location.y == x
            finally:
                if writeback:
                    handlers.remove(post)
    print("END_WALKS", flush=True)
    if os.getenv("MIXAR_UNDO_GRAPH") == "verify":
        from history_refresh import refresh
        refresh("quiet")
        walk(bpy.ops.ed.undo)
        refresh("edit")
        walk(bpy.ops.ed.redo)
    if not material:
        outliner(times)
    assert all(len(v) in (3, 10) for v in times.values())
    print("HEADLESS_MEDIAN_MS", {k: round(median(v), 2) for k, v in times.items()}, flush=True)


if __name__ == "__main__":
    assert bpy.app.background and __debug__
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if args == ["--profile-push"]:
        measure(False, profile=True)
    elif args == ["--measure-material"]:
        measure(False, material=True)
    elif args in (["--measure"], ["--measure-driver"]):
        measure(args == ["--measure-driver"])
    else:
        assert not args, args
        counterexamples()
