# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run in factory startup, in a window or with -b. Never flush between a walk and its reads."""
import json
import sys
import traceback

import bpy
from mathutils import Matrix


def matrices():
    objects = bpy.data.objects
    target = objects["Cube"]
    return (target.matrix_world.copy(), target.matrix_local.copy(),
            objects["Child"].matrix_world.copy(), objects["Follower"].matrix_world.copy())


def expected(x):
    return tuple(Matrix.Translation((x, y, 0)) for y in (0, 0, 3, 0))


def exercise(large, reader):
    ctx = bpy.context
    ctx.window_manager.mixar_per_tab_undo = True
    collection = ctx.scene.collection

    def empty(name):
        obj = bpy.data.objects.new(name, None)
        collection.objects.link(obj)
        return obj

    if large:
        for i in range(2100):
            empty(f"Padding {i}")
    target = bpy.data.objects["Cube"]
    child = empty("Child")
    child.parent = target
    child.location.y = 3
    follower = empty("Follower")
    follower.constraints.new('COPY_LOCATION').target = target
    target.location.x = 2
    ctx.view_layer.update()
    assert bpy.ops.ed.undo_push(message="Before") == {'FINISHED'}
    target.location.x = 7
    if reader:
        target.color[0] = 0.25
    assert bpy.ops.ed.undo_push(message="After") == {'FINISHED'}
    assert matrices() == expected(7)
    events = []

    def record(name):
        def observe(scene):
            events.append((name, bpy.data.objects["Cube"].location.x, matrices()))
        return observe

    callbacks = [(getattr(bpy.app.handlers, name), record(name))
                 for name in ("undo_pre", "undo_post", "redo_pre", "redo_post")]
    for handlers, callback in callbacks:
        handlers.append(callback)
    try:
        for direction, before, after, label in (("undo", 7, 2, "Before"), ("redo", 2, 7, "After")):
            events.clear()
            result = getattr(bpy.ops.ed, direction)()
            actual = matrices()
            step = next(s for s in json.loads(ctx.window_manager.mixar_undo_history)["steps"]
                        if s["name"] == label)
            assert result == {'FINISHED'} and actual == expected(after), (direction, actual)
            assert step["translation_in_place"] == (not reader), step
            assert step["live_batch"] == reader, step
            assert (step["owners"] >= 2048) == large
            # Handlers run inside the operator. Re-read objects have a fresh
            # runtime, retained objects still have the previous evaluation.
            old = expected(before)
            pending = (Matrix.Identity(4), Matrix.Identity(4), old[2], Matrix.Identity(4))
            assert events == [(direction + "_pre", before, old),
                              (direction + "_post", after, pending if reader else old)], events
        if reader:
            # A post-handler can be the first consumer of the restored graph.
            evaluated = []

            def read_graph(scene):
                graph = ctx.evaluated_depsgraph_get()
                evaluated.append(tuple(bpy.data.objects[n].evaluated_get(graph).matrix_world.copy()
                                       for n in ("Cube", "Child", "Follower")))

            for name, x in (("undo", 2), ("redo", 7)):
                handlers = getattr(bpy.app.handlers, name + "_post")
                handlers.append(read_graph)
                try:
                    assert getattr(bpy.ops.ed, name)() == {'FINISHED'}
                    assert matrices() == expected(x)
                    assert evaluated.pop() == expected(x)[1:]
                finally:
                    handlers.remove(read_graph)
    finally:
        for handlers, callback in callbacks:
            handlers.remove(callback)


if __name__ == "__main__":
    try:
        if {"--touch", "--sessions", "--fallback", "--forced", "--images"}.intersection(sys.argv):
            import runpy
            from pathlib import Path
            cases = runpy.run_path(str(Path(__file__).with_name("undo_mode_cases.py")))
            if "--images" in sys.argv:
                images = runpy.run_path(str(Path(__file__).with_name("undo_image_strokes.py")))
                images["run"](bpy, cases["fresh_window"], "--baseline" in sys.argv)
            if "--forced" in sys.argv:
                forced = runpy.run_path(str(Path(__file__).with_name("undo_forced_sessions.py")))
                forced["run"](bpy, cases["fresh_window"])
            if "--fallback" in sys.argv:
                fallback = runpy.run_path(str(Path(__file__).with_name("undo_mode_fallback.py")))
                fallback["run"](bpy, cases)
            if "--touch" in sys.argv:
                cases["touched"](bpy, cases["MODES"])
            if "--sessions" in sys.argv:
                for mode in ("SCULPT", "DYNTOPO", "EDIT"):
                    for active in (True, False):
                        cases["mode_history"](bpy, mode, active)
        else:
            exercise("--large" in sys.argv, "--reader" in sys.argv)
        print("EVALUATION_OK", flush=True)
    except BaseException:
        if bpy.app.background:
            raise
        traceback.print_exc()
        sys.exit(1)
    if not bpy.app.background:
        # -P runs before the window event loop. Use Blender's Python exit
        # handler instead of queuing a delayed Quit event during startup.
        sys.exit(0)
