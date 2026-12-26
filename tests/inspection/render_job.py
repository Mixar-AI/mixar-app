# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the staged inspection through Blender's modal render job and timer completion."""
import base64
from pathlib import Path
import sys
import threading
import time
import traceback

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkout
from edit_trace import EditTrace
from quit_probe import QuitProbe

failure_gates = []


def plane(name, color):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    shader = next(n for n in material.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    shader.inputs['Base Color'].default_value = color
    mesh.materials.append(material)
    return mesh


def scenario():
    assert not bpy.app.background and sys.large_scene_mode == "mixar"
    # The startup device pass retries while a render owns the slot and writes
    # Render Region on every fresh Cycles scene. Let it finish before setup.
    render_device_module = sys.modules["mixar.bootstrap.render_device_module"]
    deadline = time.monotonic() + 60
    while (not sys.modules["bootstrap"]._ui_loading_complete or
           bpy.app.timers.is_registered(render_device_module._apply)):
        assert time.monotonic() < deadline, "Mixar UI or render defaults still starting"
        yield .1
    preview = checkout.load()
    native = preview.inspection_job.inspection_capture._native()
    assert native, "BUILD lacks the native render mask"
    win = preview._document_window()
    displayed = win.scene
    displayed.render.engine = 'CYCLES'
    displayed.cycles.device = 'CPU'
    displayed.cycles.preview_samples = 0
    subject = bpy.data.objects.new("Subject", plane("Green", (0, 1, 0, 1)))
    blocker = bpy.data.objects.new("Blocker", plane("Red", (1, 0, 0, 1)))
    subject.location.z, blocker.location.z = 4, 5
    displayed.collection.objects.link(subject)
    displayed.collection.objects.link(blocker)
    for i in range(60):
        group = bpy.data.collections.new(f"Group {i}")
        for j in range(500):
            obj = bpy.data.objects.new(f"Part {i} {j}", blocker.data)
            obj.location = (10 + 3 * i, 3 * j, 0)
            group.objects.link(obj)
        displayed.collection.children.link(group)
    variant = sys.argv[-1]
    control = variant.endswith("_control")
    edit = variant.startswith("edit")
    idle = variant.startswith("edit_idle")
    shown = not variant.startswith("unshown")
    source = displayed if shown else displayed.copy()
    source.frame_current = 41
    locked = variant in {"unshown", "shown_locked"}
    source.render.use_lock_interface = locked
    source.render.use_single_layer = True
    source.render.image_settings.compression = 87
    layer = source.view_layers.new("Agent layer")
    if not shown or not source.camera:
        camera = bpy.data.objects.new("Marker camera", bpy.data.cameras.new("Marker camera"))
        source.collection.objects.link(camera)
        camera.location = (1000, 1000, 10)
        source.camera = camera
        source.timeline_markers.new("Cut", frame=41).camera = camera
    view = next(a.spaces.active for a in win.screen.areas if a.type == "VIEW_3D")
    view.shading.type = "RENDERED"
    subject.tag = False
    yield 1.0

    def state():
        def scene_state(scene):
            return (scene.frame_current, scene.frame_subframe, scene.camera, scene.world,
                    scene.render.use_lock_interface, scene.cycles.device, scene.cycles.use_denoising,
                    scene.render.use_border, scene.render.image_settings.compression)
        return (win.scene, win.view_layer, scene_state(displayed), scene_state(source),
                view.shading.type, len(bpy.data.scenes), group.users, subject.users, blocker.users,
                subject.hide_render, blocker.hide_render, layer.objects.active)

    assert any(w.scene == source for w in bpy.context.window_manager.windows) == shown
    assert not blocker.hide_render and view.shading.type == "RENDERED"

    # A hidden layer gets no ordinary window tick. Drain it on both sides
    # of the measurement so tags cannot sit pending until the next tab switch.
    def flush():
        win.view_layer.update()
        layer.update()

    flush()
    yield .25
    flush()
    before = state()
    counts = len(bpy.data.objects), blocker.data.users
    roles = {displayed.session_uid: 'displayed+agent' if shown else 'displayed'}
    if not shown:
        roles[source.session_uid] = 'agent'
    user_ids = {item.session_uid for ids in (
        bpy.data.scenes, bpy.data.objects, bpy.data.collections, bpy.data.meshes,
        bpy.data.cameras, bpy.data.lights, bpy.data.materials, bpy.data.worlds,
        (displayed.collection, source.collection)) for item in ids}
    updates = set()
    pending = []
    trace = EditTrace(win.view_layer, layer, native, idle) if edit else None

    def check_graphs(stage):
        # Inspect existing graphs without evaluating them. A post callback can
        # arrive much later than the tag, especially on a hidden view layer.
        tagged = set()
        for vl in (win.view_layer, layer):
            graph = vl.depsgraph
            expected = bool(idle and vl == layer and trace.additions)
            if native("changed", 0, graph) != expected:
                pending.append((stage, vl.id_data.name, vl.name, expected))
            for kind in ('SCENE', 'WORLD', 'OBJECT', 'CAMERA', 'LIGHT', 'COLLECTION'):
                if graph.id_type_updated(kind):
                    tagged.add((vl.id_data.name, vl.name, kind))
        return tagged

    def trace_step(name, fn):
        def checked(*args):
            before_types = check_graphs("before " + name)
            try:
                return fn(*args)
            finally:
                # A private allocation may still have a type flag pending on
                # the hidden graph. Neither step may add a new broadcast.
                added = check_graphs("after " + name) - before_types
                if added:
                    pending.append((name, "type broadcasts", sorted(added)))
        return checked

    preview._read_png = trace_step("save_render", preview._read_png)
    preview.render_scene.remove_inspection = trace_step("delete", preview.render_scene.remove_inspection)
    additions = trace.additions if edit else set()
    main_thread = threading.get_ident()
    checkpoints = [(threading.Event(), threading.Event(), target)
                   for target in (displayed.collection, group)]
    failure_gates.extend(linked for _, linked, _ in checkpoints)
    synchronized = []
    renders, viewport_updates = [], []
    dispatch = []
    invoke = preview.inspection_job.invoke

    def observe_invoke(*args):
        # Blender's locked viewport cleanup marks every object with ID_TAG_DOIT.
        # Observe it before any later operation can repurpose that scratch bit.
        before_tag = subject.tag
        status = invoke(*args)
        dispatch.append((bpy.context.window_manager.is_interface_locked, before_tag, subject.tag))
        return status

    preview.inspection_job.invoke = observe_invoke

    def checkpoint(index):
        dispatched, linked, _ = checkpoints[index]
        if edit and not dispatched.is_set() and threading.get_ident() != main_thread:
            dispatched.set()
            synchronized.append(linked.wait(timeout=30))

    def render_pre(_scene, *_):
        # Do not touch RNA here. Reading the layer could itself cause a sync.
        renders.append(threading.get_ident())
        checkpoint(0)

    def frame_pre(_scene, *_):
        # Inside engine_depsgraph_init, after the pipeline graph has been
        # evaluated and the engine graph allocated, before its layer sync.
        if checkpoints[0][1].is_set():
            checkpoint(1)

    def graph_pre(scene, *_):
        if scene.get('mixar_internal_render_scene'):
            viewport_updates.append(scene.name)

    def graph_post(scene, graph):
        if graph.mode != 'VIEWPORT':
            return
        if edit:
            trace.post(scene, graph)
            return
        changed = {}
        for update in graph.updates:
            original = update.id.original
            uid = original.session_uid
            changed[uid] = original
        for uid in user_ids.intersection(changed):
            original = changed[uid]
            phase = 'finished' if preview._job is None else ('invoked' if dispatch else 'preparing')
            updates.add((phase, scene.name, graph.view_layer.name, f"uid={uid}",
                         roles.get(uid, original.bl_rna.identifier), original.name_full))

    bpy.app.handlers.render_pre.append(render_pre)
    bpy.app.handlers.frame_change_pre.append(frame_pre)
    bpy.app.handlers.depsgraph_update_pre.append(graph_pre)
    bpy.app.handlers.depsgraph_update_post.append(graph_post)
    # Capture direct scene tag flags in app.log without tracing fixture creation.
    if not edit:
        bpy.app.debug_depsgraph_tag = True
    key = "a" * 32
    params = dict(view="top", shading="material", width=128, height=96,
                  focus_objects=[subject.name], include_touching=False)
    probe = QuitProbe(preview, variant[5:]) if variant.startswith("quit_") else None
    if probe:
        failure_gates.append(probe.release)
    with bpy.context.temp_override(window=win):
        with bpy.context.temp_override(scene=source, view_layer=layer):
            if control:
                preview._install()
                bpy.context.evaluated_depsgraph_get()
            else:
                result = preview.start(bpy.context, key, inspection=params)
                assert result["status"] == "running" and preview._job.get("preparing"), result
    if probe:
        probe.arm()
        deadline = time.monotonic() + 120
        while not probe.entered.is_set():
            assert time.monotonic() < deadline and preview.poll(key)["status"] == "running"
            yield .01
        return  # tick requests quit with the worker still waiting in the target phase.
    if control:
        for _, linked, collection in checkpoints:
            yield .01
            assert not bpy.app.is_job_running('RENDER') and preview._job is None
            trace.link(blocker, collection, linked)
    else:
        while result["status"] == "running":
            yield .01 if edit else .1
            for dispatched, linked, collection in checkpoints:
                if dispatched.is_set() and not linked.is_set():
                    assert bpy.app.is_job_running('RENDER')
                    trace.link(blocker, collection, linked)
            result = preview.poll(key)
    yield .25
    if edit:
        trace.stage = 'final drain'
    flush()
    bpy.app.debug_depsgraph_tag = False
    bpy.app.handlers.render_pre.remove(render_pre)
    bpy.app.handlers.frame_change_pre.remove(frame_pre)
    bpy.app.handlers.depsgraph_update_pre.remove(graph_pre)
    bpy.app.handlers.depsgraph_update_post.remove(graph_post)
    if edit:
        trace.finish()
    if control:
        assert not renders and not viewport_updates and state() == before
        return
    result = preview.poll(key)
    assert result["status"] == "done", result.get("error")
    assert result["capture_method"] == "native_async" and result["engine"] == "CYCLES"
    assert result["focus"]["hidden"] >= 30001
    assert len(renders) == 1 and renders[0] != threading.get_ident(), renders
    assert not viewport_updates, viewport_updates
    assert preview._job is None and not preview.render_slot.busy()
    assert not updates and not pending, dict(
        variant=variant, locked=locked, pending=pending, unique_user_ids=len({row[3] for row in updates}),
        updates=sorted(updates)[:10])
    assert dispatch == [(locked, False, False)], dispatch
    assert not bpy.context.window_manager.is_interface_locked
    assert state() == before
    assert len(bpy.data.objects) == counts[0] + len(additions)
    assert blocker.data.users == counts[1] + len(additions)
    if edit:
        assert synchronized == [True, True] and len(additions) == 2
        assert result['scene_advanced'] is True
    else:
        assert result['scene_advanced'] is False, (result['render_revision'], result['scene_revision'])
        assert result['render_revision'] == result['scene_revision'] == preview._revision
    assert not any(s.get("mixar_internal_render_scene") for s in bpy.data.scenes)
    Path("inspection.png").write_bytes(base64.b64decode(result["image_base64"], validate=True))


steps = scenario()


def tick():
    try:
        return next(steps)
    except StopIteration:
        print("INSPECTION PASS", flush=True)
    except Exception:
        # An earlier failure must not leave a job waiting for the next tick
        # while WM joins it. Normal quit probes stay gated until exit_pre.
        for gate in failure_gates:
            gate.set()
        traceback.print_exc()
        print("RENDER active at failure", bpy.app.is_job_running("RENDER"), flush=True)
    bpy.ops.wm.quit_blender()


bpy.context.preferences.view.show_splash = False
bpy.context.preferences.view.use_save_prompt = False
bpy.app.timers.register(tick, first_interval=1.0)
