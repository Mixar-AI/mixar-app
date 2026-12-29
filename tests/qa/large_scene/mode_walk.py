# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measure isolated operator calls with a persistent mode session."""
import json
import os
import sys
import traceback
from statistics import median
from time import perf_counter

import bpy


def graph_guard():
    wm = bpy.context.window_manager
    if not hasattr(wm, 'mixar_per_tab_undo') or "--baseline" in sys.argv:
        return lambda **kw: None
    graph = bpy.context.view_layer.depsgraph.as_pointer()
    wm.mixar_graph_watch()
    before = wm.mixar_graph_fallback

    counts = json.loads(wm.mixar_graph_counts)

    def check(transition=False):
        nonlocal counts
        ctx = bpy.context
        assert graph and ctx.view_layer.depsgraph.as_pointer() == graph
        current = json.loads(wm.mixar_graph_counts)
        # Most walks have a positive evaluation even with no relations
        # pass. Probe otherwise idle guards outside the operator timer.
        if transition or current == counts:
            wm.mixar_graph_watch(tag=True)
            ctx.view_layer.update()
            counts = json.loads(wm.mixar_graph_counts)
            assert counts[1] == current[1] + 1
        else:
            counts = current
        assert wm.mixar_graph_fallback == before, (before, wm.mixar_graph_fallback)
    return check


def check_transition(check):
    bpy.context.view_layer.update()
    check(transition=True)


def switch(mode):
    check = graph_guard()
    start = perf_counter()
    assert bpy.ops.object.mode_set(mode=mode) == {'FINISHED'}
    elapsed = (perf_counter() - start) * 1000
    check_transition(check)
    print("MODE_SWITCH", mode, round(elapsed, 3), flush=True)
    return elapsed


def enter(mode, exclude=()):
    ctx = bpy.context
    layer = ctx.view_layer
    subject = next(ob for ob in layer.objects if ob.name not in exclude and ob.type == 'MESH'
                   and not ob.parent and not ob.constraints and ob.visible_get()
                   and not ob.animation_data and not ob.modifiers)
    for ob in ctx.selected_objects:
        ob.select_set(False)
    subject.select_set(True)
    layer.objects.active = subject
    if mode == 'POSE':
        bpy.ops.object.armature_add()
        subject = layer.objects.active
    dynamic = mode == 'DYNTOPO'
    if mode != 'OBJECT':
        layer.update()
        print("MODE_GUARD_BEGIN", file=sys.stderr, flush=True)
        switch('SCULPT' if dynamic else mode)
    if dynamic:
        check = graph_guard()
        assert bpy.ops.sculpt.dynamic_topology_toggle() == {'FINISHED'}
        check_transition(check)
    subject.select_set(False)
    return subject.name


def sequence(mode, touch, count, material=False, leave=False):
    ctx = bpy.context
    wm = ctx.window_manager
    mixar = hasattr(wm, "mixar_per_tab_undo")
    if mixar:
        wm.mixar_per_tab_undo = True
    ctx.view_layer.update()
    print("MODE_SCENE", len(ctx.scene.objects), mode, touch, flush=True)
    assert bpy.ops.ed.undo_push(message="Start") == {'FINISHED'}
    subject = enter(mode)
    check = graph_guard()
    if '--switches' in sys.argv:
        assert mode not in {'OBJECT', 'DYNTOPO'}
        times = {key: [] for key in ('OBJECT', mode)}
        for _ in range(count):
            for key in times:
                yield
                times[key].append(switch(key))
                check()
        print('SWITCH_MEDIAN', {k: median(v) for k, v in times.items()}, flush=True)
        return
    target = next(ob for ob in ctx.view_layer.objects if ob.name != subject and ob.type == 'MESH'
                  and ob.visible_get() and not ob.animation_data and not ob.modifiers)
    # The memfile writer strips EDIT. Use a real Edit step as the exit
    # anchor so undo re-enters through the edit decoder.
    edit_exit = leave and mode == "EDIT"
    selected = bpy.data.objects[subject] if edit_exit else target
    selected.select_set(True)
    ctx.view_layer.objects.active = selected
    name = subject if touch or leave else target.name
    ctx.view_layer.update()
    assert bpy.ops.ed.undo_push(message="Setup") == {"FINISHED"}
    yield
    assert bpy.ops.ed.undo_push(message="Anchor") == {'FINISHED'}
    yield

    def socket():
        tree = bpy.data.materials[material_name].node_tree
        return next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED').inputs["Roughness"]

    def read():
        if leave:
            return bpy.data.objects[name].mode
        return socket().default_value if material else bpy.data.objects[name].location.x

    if material:
        excluded = {m for m in getattr(bpy.data.objects[subject].data, "materials", ()) if m}
        material_name = next(m.name for m in bpy.data.materials if m not in excluded and m.node_tree)
    start = read()
    if leave:
        ctx.view_layer.objects.active = bpy.data.objects[subject]
        switch('OBJECT')
        ctx.view_layer.objects.active = selected
        assert bpy.ops.ed.undo_push(message="Leave") == {'FINISHED'}
    elif material:
        socket().default_value = .875 if start != .875 else .125
        assert bpy.ops.ed.undo_push(message="Material") == {'FINISHED'}
    elif touch or bpy.app.background:
        if touch:
            bpy.data.objects[name].location.x += 1
        else:
            assert bpy.ops.transform.translate(value=(1, 0, 0)) == {'FINISHED'}
        assert bpy.ops.ed.undo_push(message="Change") == {'FINISHED'}
    else:
        assert bpy.ops.transform.translate('EXEC_DEFAULT', True, value=(1, 0, 0)) == {'FINISHED'}
    check()
    end = read()
    assert start != end
    times = {"undo": [], "redo": []}
    for i in range(count):
        for key, value in (("undo", start), ("redo", end)):
            yield
            print("MODE_BEGIN", key, i, flush=True)
            op = getattr(bpy.ops.ed, key)
            t = perf_counter()
            result = op()
            ms = (perf_counter() - t) * 1000
            times[key].append(ms)
            print("MODE_END", key, round(ms, 2), bpy.data.objects[subject].mode, flush=True)
            assert result == {'FINISHED'} and read() == value
            check()
            if mixar and "--baseline" not in sys.argv:
                rows = json.loads(wm.mixar_undo_history)["steps"]
                row = next(r for r in rows if r['cursor'])
                if edit_exit and key == 'undo':
                    assert row['type'] == 'EDIT_MESH', row
                elif touch or leave:
                    assert not row['translation_in_place'] and not row['live_batch'], row
                    assert row["declined"] == ("no source" if edit_exit else "mode session"), row
                else:
                    assert row['translation_in_place'] and not row['declined'], row
                    assert bpy.data.objects[subject].mode == ('SCULPT' if mode == 'DYNTOPO' else mode)
                print("MODE_PATH", row["declined"], row["translation_in_place"], row["live_batch"],
                      row["last_reread"], flush=True)
    if not leave and mode != 'OBJECT':
        ctx.view_layer.objects.active = bpy.data.objects[subject]
        switch('OBJECT')
        check()
    print("MODE_MEDIAN", mode, {k: round(median(v), 2) for k, v in times.items()}, flush=True)


if __name__ == "__main__":
    os.environ["MIXAR_DEG_TRACE"] = "1"
    args = sys.argv[sys.argv.index("--") + 1:]
    actions = sequence(args[0], "--touch" in args, int(args[1]), "--material" in args,
                       "--exit" in args)
    if bpy.app.background:
        list(actions)
    else:
        def tick():
            try:
                next(actions)
                return 0.1
            except StopIteration:
                pass
            except Exception:
                traceback.print_exc()
                sys.exit(1)
            bpy.ops.wm.quit_blender()

        bpy.app.timers.register(tick, first_interval=1)
