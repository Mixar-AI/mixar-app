# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""UI actions. Yield after an event to give handlers, notifiers and draw a real pass."""
from contextlib import contextmanager
from itertools import islice
import math
import os
import time

import bpy


def view():
    for w in bpy.context.window_manager.windows:
        if w.screen is None:
            continue
        for a in w.screen.areas:
            if a.type == 'VIEW_3D':
                region = next(r for r in a.regions if r.type == 'WINDOW')
                return w, a, region
    raise AssertionError("no 3D Viewport")


@contextmanager
def context():
    w, area, region = view()
    with bpy.context.temp_override(window=w, area=area, region=region):
        yield


def done(status):
    if 'FINISHED' not in status:
        raise AssertionError(str(status))


def push():
    done(bpy.ops.ed.undo_push(message="Large scene edit"))


def target():
    # Resolved anew after every Main replacement.
    obj = view()[0].view_layer.objects.active
    if obj is None:
        raise AssertionError("lost active object")
    return obj


def prepare():
    with context():
        layer = bpy.context.view_layer
        obj = next((o for o in layer.objects if o.type == 'MESH' and o.is_editable
                    and not o.hide_select and o.visible_get()), None)
        assert obj is not None and obj.mode == 'OBJECT', "need a visible editable mesh"
        if bpy.context.selected_objects:
            done(bpy.ops.object.select_all(action='DESELECT'))
        layer.objects.active = obj
        obj.select_set(True)
        assert bpy.context.selected_objects == [obj], "cannot isolate editable mesh"
        return obj.name


def moved(name, x):
    obj = target()
    assert obj.name == name and math.isclose(obj.location.x, x, abs_tol=.0001), (
        name, obj.name, obj.location.x, x)


def move(objects):
    for obj in objects:
        obj.location.x += 1
    push()


def moving_objects(many, name):
    objects = [target()]
    if many:
        objects.extend(islice((o for o in view()[0].view_layer.objects
                               if o.name != name and o.is_editable), 999))
        assert len(objects) > 1, "move_many requires two editable objects"
    return objects


def event(kind, value, dx=0, dy=0, **modifiers):
    w, _, r = view()
    assert r.width > 160 and r.height > 100, "viewport too small"
    xy = (r.x + r.width // 2 + dx, r.y + r.height // 2 + dy)
    result = w.event_simulate(type=kind, value=value, x=xy[0], y=xy[1], **modifiers)
    assert result is not None, "event_simulate failed"
    return xy


def press(key, **modifiers):
    event(key, 'PRESS', **modifiers)
    event(key, 'RELEASE', **modifiers)


def binding(operation):
    items = bpy.context.window_manager.keyconfigs.active.keymaps['Screen'].keymap_items
    key = next(k for k in items if k.active and k.idname == operation and k.type == 'Z'
               and k.value == 'PRESS' and not k.any)
    return {m: bool(getattr(key, m)) for m in ('ctrl', 'shift', 'alt', 'oskey')}


class WM_OT_bench_motion(bpy.types.Operator):
    bl_idname = "wm.bench_motion"
    bl_label = "Benchmark mouse delivery"
    received = None
    stop = False

    def invoke(self, context, event):
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if type(self).stop:
            return {'FINISHED', 'PASS_THROUGH'}
        if event.type == 'MOUSEMOVE':
            type(self).received = (event.mouse_x, event.mouse_y)
        return {'PASS_THROUGH'}


def mouse_setup(case, rendered):
    space = view()[1].spaces.active
    if case == "mouse_move" and rendered:
        scene = view()[0].scene
        scene.render.engine = 'CYCLES'
        if os.environ.get("LARGE_SCENE_GPU"):
            prefs = bpy.context.preferences.addons["cycles"].preferences
            prefs.compute_device_type = 'CUDA'  # Mixar's Linux build has no OptiX.
            prefs.refresh_devices()
            for device in prefs.devices:
                device.use = device.type == 'CUDA'
            assert any(device.use for device in prefs.devices), "no CUDA device"
            scene.cycles.device = 'GPU'
            scene.cycles.preview_samples = 4096  # Keep sampling for the whole measurement.
        else:
            scene.cycles.device = 'CPU'
            scene.cycles.preview_samples = 4
        space.shading.type = 'RENDERED'
    else:
        space.shading.type = 'SOLID'
    if case == "mouse_move":
        bpy.utils.register_class(WM_OT_bench_motion)
        with context():
            assert 'RUNNING_MODAL' in bpy.ops.wm.bench_motion('INVOKE_DEFAULT')
    event('MOUSEMOVE', 'NOTHING')
    gpu = os.environ.get("LARGE_SCENE_GPU")
    yield (20 if gpu else 2) if rendered and case == "mouse_move" else .25


def inputs(bench, orbit):
    def rotation():
        return tuple(view()[1].spaces.active.region_3d.view_rotation)
    before = rotation()
    if orbit:
        event('MIDDLEMOUSE', 'PRESS')
        yield 0
    for i in range(1, 13 if bench.quick else 61):
        dx = i if not bench.quick else 4 * i
        xy = yield from bench.call(event, 'MOUSEMOVE', 'NOTHING', dx, i % 20)
        if not orbit:
            assert WM_OT_bench_motion.received == xy, ("mouse delivery", xy, WM_OT_bench_motion.received)
    if orbit:
        event('MIDDLEMOUSE', 'RELEASE', dx, i % 20)
        yield 0
        assert rotation() != before, "middle mouse drag did not orbit"
    else:
        WM_OT_bench_motion.stop = True
        event('MOUSEMOVE', 'NOTHING')
        yield 0


def edit(bench, case):
    name, x = target().name, target().location.x
    count = 3 if bench.quick else 10
    if case in ("move_one", "move_many"):
        def objects():
            return moving_objects(case == "move_many", name)
        coords = {o.name: o.location.x for o in objects()}
        for i in range(count):
            yield from bench.call(move, objects(), override=True)
            moved(name, x + i + 1)
        final = objects()
        assert len(final) == len(coords)
        assert all(math.isclose(o.location.x, coords[o.name] + count, abs_tol=.0001) for o in final)
        bench.extra["objects_per_move"] = len(coords)
    elif case == "select_toggle":
        for i in range(count * 2):
            selected = bool(i % 2)
            yield from bench.call(press, 'A', alt=not selected)
            assert target().select_get(view_layer=view()[0].view_layer) == selected
    elif case == "duplicate_delete":
        n = len(bpy.data.objects)
        for i in range(count):
            done((yield from bench.call(bpy.ops.object.duplicate, 'EXEC_DEFAULT', True, override=True)))
            assert len(bpy.data.objects) == n + 1 and target().name != name
            done((yield from bench.call(bpy.ops.object.delete, 'EXEC_DEFAULT', True, override=True)))
            assert len(bpy.data.objects) == n
            with context():
                original = bpy.context.view_layer.objects[name]
                bpy.context.view_layer.objects.active = original
                original.select_set(True)
    elif case == "undo_redo":
        for op, steps in (("ed.undo", range(9, -1, -1)), ("ed.redo", range(1, 11))):
            modifiers = binding(op)
            for step in steps:
                yield from bench.call(press, 'Z', **modifiers)
                moved(name, x - 10 + step)
    else:
        raise ValueError(case)


def scripts(bench, count):
    name, x = target().name, target().location.x
    script = "import bpy\nbpy.context.view_layer.objects.active.location.x += 1"
    if bench.full:
        from mixar.modules.space_mixie_chat.core.executor import get_executor
        from mixar.modules.space_mixie_chat.core.main_thread_routing import archive_history
        executor = get_executor()
    # Run the entire burst in one callback, while retaining per-script timings.
    for i in range(count):
        start = time.perf_counter()
        with context():
            if bench.full:
                result = executor.execute(script, push_undo=True, tool_name="execute_bpy_script")
                assert result.success and "Undo checkpoint unavailable" not in result.output, result
                assert name in result.modified_objects, result
                archive_history("execute_bpy_script", script, result.to_dict(), bpy.context.scene,
                                f"{bench.meter.case}-{i}")
            else:
                push()
                exec(script, {})
        moved(name, x + i + 1)
        bench.meter.sync.append((time.perf_counter() - start) * 1000)
    bench.meter.ops.extend(bench.meter.sync)
    yield 0
