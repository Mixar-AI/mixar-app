# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Memfile and graph cases shared by the undo and relations replays."""
import json
import os
import sys

MODES = ('EDIT', 'SCULPT', 'DYNTOPO', 'TEXTURE_PAINT', 'VERTEX_PAINT', 'WEIGHT_PAINT', 'POSE')
CASES = ('move', 'material_node', 'add', 'delete', 'hide', 'show', 'link', 'batch')


def check_switch(ctx, graph, before):
    wm = ctx.window_manager
    assert graph and ctx.view_layer.depsgraph.as_pointer() == graph
    passes = json.loads(wm.mixar_graph_counts)[1]
    wm.mixar_graph_watch(tag=True)
    ctx.view_layer.update()
    assert json.loads(wm.mixar_graph_counts)[1] == passes + 1
    assert wm.mixar_graph_fallback == before, (before, wm.mixar_graph_fallback)


def setup(bpy, mode, active, toggle=None, guard=False):
    ctx = bpy.context
    layer = ctx.view_layer
    for ob in ctx.selected_objects:
        ob.select_set(False)
    if mode == 'POSE':
        bpy.ops.object.armature_add()
        ob = layer.objects.active
    else:
        bpy.ops.mesh.primitive_cube_add(location=(0, 4, 0))
        ob = layer.objects.active
    ob.name = 'Bystander'
    if mode != 'OBJECT':
        actual = 'SCULPT' if mode == 'DYNTOPO' else mode
        layer.update()
        if guard:
            graph = layer.depsgraph.as_pointer()
            ctx.window_manager.mixar_graph_watch()
            before = ctx.window_manager.mixar_graph_fallback
        result = toggle() if toggle else bpy.ops.object.mode_set(mode=actual)
        assert result == {'FINISHED'} and ob.mode == actual
        if mode == 'DYNTOPO':
            assert bpy.ops.sculpt.dynamic_topology_toggle() == {'FINISHED'}
    if not active:
        layer.objects.active = bpy.data.objects["Subject"]
    layer.update()
    if guard and mode != "OBJECT":
        check_switch(ctx, graph, before)
    return ob


def projection(bpy):
    paint = bpy.context.tool_settings.image_paint
    return (paint.brush, paint.canvas, paint.stencil_image, paint.clone_image,
            paint.use_stencil_layer, paint.missing_uvs, paint.missing_materials,
            paint.missing_stencil, paint.missing_texture)


def check_session(bpy, mode, active, held):
    ob = bpy.data.objects["Bystander"]
    assert ob.mode == ('SCULPT' if mode == 'DYNTOPO' else mode)
    assert (bpy.context.view_layer.objects.active == ob) == active
    assert ob == held[0] and ob.data == held[1]
    if mode == 'DYNTOPO':
        assert ob.use_dynamic_topology_sculpting
    if mode == 'POSE':
        assert ob.pose.bones[0] == held[2]
    if mode == 'TEXTURE_PAINT':
        assert projection(bpy) == held[2]
    if mode == 'EDIT':
        import bmesh
        assert held[2].is_valid
        assert max(v.co.z for v in bmesh.from_edit_mesh(ob.data).verts) == 7


def alter(bpy, case):
    data, scene = bpy.data, bpy.context.scene
    subject = data.objects["Subject"]
    if case == 'add':
        scene.collection.objects.link(data.objects.new("Added", None))
    elif case == 'delete':
        data.objects.remove(data.objects["Added"], do_unlink=True)
    elif case in {'hide', 'show'}:
        data.objects["Other"].hide_viewport = case == 'hide'
    elif case == 'link':
        data.collections["Group"].objects.link(subject)
    elif case == 'parent':
        subject.parent = data.objects["Extra000000"]
    elif case == 'modifier':
        subject.modifiers.new("Thickness", 'SOLIDIFY')
    elif case == 'batch':
        subject.color[0] = 0.25
    elif case == 'move':
        subject.location.x += 3
    elif case == 'material_node':
        tree = data.materials["Paint"].node_tree
        next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED').inputs['Roughness'].default_value = .79
    else:
        raise ValueError(case)


def mark(*args):
    print("PATCH_SESSION", *args, file=sys.stderr, flush=True)


def replay(api, path, mode, active, reference):
    bpy = api.bpy
    bpy.ops.wm.read_factory_settings(use_empty=True)
    assert bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False) == {'FINISHED'}
    wm = bpy.data.window_managers[0]
    wm.mixar_per_tab_undo = True
    api.operator(bpy.ops.ed.undo_push, message="Initialize")
    w = api.window()
    with bpy.context.temp_override(window=w, screen=w.screen):
        ob = setup(bpy, mode, active)
        bpy.data.objects["Other"].constraints[0].target = bpy.data.objects["Extra000000"]
        bpy.context.view_layer.update()
    states, paths = {}, {}
    for case in CASES:
        def checkpoint():
            api.window().view_layer.update()
            assert wm.mixar_undo_push(case, scene=api.window().scene)

        checkpoint()
        alter(bpy, case)
        checkpoint()
        if not reference:
            held = [ob, ob.data]
            if mode == 'POSE':
                held.append(ob.pose.bones[0])
            elif mode == 'TEXTURE_PAINT':
                held.append(projection(bpy))
            elif mode == 'EDIT':
                import bmesh
                bm = bmesh.from_edit_mesh(ob.data)
                v = next(iter(bm.verts))
                v.co.z = 7
                held.append(v)
        for direction in ('undo', 'redo'):
            mark(mode, active, case, direction, reference)
            graph = api.window().view_layer.depsgraph.as_pointer()
            wm.mixar_graph_watch()
            counts = json.loads(wm.mixar_graph_counts)
            api.operator(getattr(bpy.ops.ed, direction))
            api.window().view_layer.update()
            assert graph and api.window().view_layer.depsgraph.as_pointer() == graph
            assert json.loads(wm.mixar_graph_counts)[1] - counts[1] <= 1
            row = api.history()
            key = case, direction
            paths[key] = (row['translation_in_place'], row['live_batch'], row['declined'])
            states[key] = api.snapshot(), tuple(bpy.data.objects["Subject"].color)
            if not reference:
                assert any(paths[key][:2]), (mode, active, key, row)
                check_session(bpy, mode, active, held)
        mark('end')
    if not reference and mode == 'EDIT':
        api.window().view_layer.objects.active = ob
        api.operator(bpy.ops.object.mode_set, mode='OBJECT')
        assert max(v.co.z for v in ob.data.vertices) == 7
    return states, paths


def run(api, path):
    for active in (False, True):
        for mode in ('OBJECT', *MODES):
            with api.env(MIXAR_UNDO_REFERENCE="1", MIXAR_UNDO_SERIAL="1"):
                reference, _ = replay(api, path, mode, active, True)
            with api.env(MIXAR_UNDO_REFERENCE="0"):
                actual, paths = replay(api, path, mode, active, False)
            for key, result in actual.items():
                assert reference[key] == result, (mode, active, key, reference[key], result)
            if mode == 'OBJECT':
                control = paths
            else:
                for key, result in paths.items():
                    assert result[:2] == control[key][:2], (mode, active, key, result, control[key])
                    # A reader can relocate the scene's render list. It can
                    # be the first differing field ahead of the changed ID.
                    reasons = {control[key][2]}
                    if key in {('link', 'redo'), ('batch', 'redo')} and result[1]:
                        reasons.add('Scene.r RenderData.views')
                    assert result[2] in reasons, (mode, active, key, result, control[key])
            print("MODE_CHECK", mode, active, len(paths), flush=True)


def graph_replay(bpy, opt):
    ctx, data = bpy.context, bpy.data
    ctx.view_layer.objects.active = None
    ctx.scene.collection.children.link(data.collections.new("Group"))
    for name in ("Subject", "Other", "Extra000000"):
        mesh = data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        ob = data.objects.new(name, mesh)
        ctx.scene.collection.objects.link(ob)
    for active in (False, True):
        for mode in MODES:
            toggles = dict(EDIT=bpy.ops.object.editmode_toggle, POSE=bpy.ops.object.posemode_toggle,
                           SCULPT=bpy.ops.sculpt.sculptmode_toggle,
                           DYNTOPO=bpy.ops.sculpt.sculptmode_toggle,
                           WEIGHT_PAINT=bpy.ops.paint.weight_paint_toggle,
                           TEXTURE_PAINT=bpy.ops.paint.texture_paint_toggle,
                           VERTEX_PAINT=bpy.ops.paint.vertex_paint_toggle)
            session = setup(bpy, mode, active, toggles[mode] if active else None,
                            guard=opt.mode != "full")
            for change in ('add', 'delete', 'parent', 'modifier', 'link', 'hide', 'show'):
                mark(mode, active, change)
                alter(bpy, change)
                ctx.view_layer.update()
                assert ctx.view_layer.objects.active == (session if active else data.objects["Subject"])
                mark('end')
            subject = data.objects["Subject"]
            subject.parent = None
            subject.modifiers.clear()
            data.collections["Group"].objects.unlink(subject)
            ctx.view_layer.objects.active = session
            ctx.view_layer.update()
            graph = ctx.view_layer.depsgraph.as_pointer()
            ctx.window_manager.mixar_graph_watch()
            before = ctx.window_manager.mixar_graph_fallback
            result = toggles[mode]() if active else bpy.ops.object.mode_set(mode='OBJECT')
            assert result == {'FINISHED'} and session.mode == 'OBJECT'
            ctx.view_layer.update()
            if opt.mode != 'full':
                check_switch(ctx, graph, before)
            for change in ('add', 'delete'):
                mark(mode, active, 'after_exit', change)
                alter(bpy, change)
                ctx.view_layer.update()
                mark('end')
            data.objects.remove(session, do_unlink=True)
            ctx.view_layer.update()
    print("PATCH_DONE", flush=True)
    if opt.gui:
        bpy.ops.wm.quit_blender()


def validate(records, opt):
    current = None
    checked = 0
    for line in records:
        assert 'mismatch' not in line and 'result=invalid' not in line, line
        if line.startswith('PATCH_SESSION end'):
            assert updates == 1, (current, updates)
            checked += 1
            current = None
        elif line.startswith('PATCH_SESSION'):
            current, updates = line.strip(), 0
        elif current and line.startswith('MIXAR_DEG result='):
            updates += 1
            expected = 'result=full reason=forced' if opt.mode == 'full' else 'result=patch reason=ok'
            assert expected in line, (current, line)
    assert checked == 18 * len(MODES)


def touched(bpy, modes):
    """Exercise the reader across object, data and mode changes."""
    for mode in modes:
        cases = ['object', 'data', 'exit']
        if mode == 'SCULPT':
            cases.extend(('material', 'reverted', 'gravity'))
        for case in cases:
            from unittest.mock import patch
            with patch.dict(os.environ, MIXAR_UNDO_REFERENCE='1', MIXAR_UNDO_SERIAL='1'):
                reference = touch_replay(bpy, mode, case)
            assert touch_replay(bpy, mode, case) == reference, (mode, case, reference)
            print("MODE_TOUCH", mode, case, flush=True)


def fresh_window(function):
    def run(bpy, *args):
        bpy.ops.wm.read_factory_settings(use_empty=False)
        window = bpy.data.window_managers[0].windows[0]
        area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
        region = next(r for r in area.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(window=window, screen=window.screen, area=area, region=region):
            return function(bpy, *args)
    return run


@fresh_window
def touch_replay(bpy, mode, case):
    states = []
    ctx = bpy.context
    wm = ctx.window_manager
    wm.mixar_per_tab_undo = True
    ctx.view_layer.objects.active.name = "Subject"
    assert bpy.ops.ed.undo_push(message="Start") == {'FINISHED'}
    ob = setup(bpy, mode, False)
    if case == 'exit':
        ctx.view_layer.objects.active = ob
    if case == 'gravity':
        ctx.scene.tool_settings.sculpt.gravity_object = bpy.data.objects['Subject']
    if case == 'material':
        ob.data.materials.append(bpy.data.materials.new('Surface'))
    ctx.view_layer.update()
    assert wm.mixar_undo_push("Before", scene=ctx.scene)
    identifier = ob.session_uid

    def state():
        item = bpy.data.objects["Bystander"]
        assert item.session_uid == identifier
        value = item.active_material.diffuse_color[0] if case == 'material' else item.data.name
        return (item.location.x, value, bpy.data.objects['Subject'].location.x,
                item.mode, item.use_dynamic_topology_sculpting)

    before = state()
    if case == 'object':
        ob.location.x += 3
    elif case == 'data':
        ob.data.name = 'Changed'
    elif case == 'material':
        ob.active_material.diffuse_color[0] = .125
    elif case == 'gravity':
        bpy.data.objects['Subject'].location.x += 1
    elif case == 'reverted':
        ob.location.x += 3
        bpy.data.objects['Subject'].location.x += 1
    else:
        assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    ctx.view_layer.update()
    assert wm.mixar_undo_push("After", scene=ctx.scene)
    after = state()
    assert after != before
    if case == 'reverted':
        ob.location.x = before[0]
        ctx.view_layer.update()
    for direction, expected in (('undo', before), ('redo', after)):
        mark(mode, 'touched', case, direction)
        graph = ctx.view_layer.depsgraph.as_pointer()
        wm.mixar_graph_watch()
        fallback = wm.mixar_graph_fallback
        counts = json.loads(wm.mixar_graph_counts)
        assert getattr(bpy.ops.ed, direction)() == {'FINISHED'}
        ctx.view_layer.update()
        step = next(s for s in json.loads(wm.mixar_undo_history)['steps'] if s['cursor'])
        assert not (step['translation_in_place'] or step['live_batch']), step
        if os.environ.get('MIXAR_UNDO_REFERENCE') != '1':
            assert step['declined'] == 'mode session', step
            if case == 'exit':
                assert graph and ctx.view_layer.depsgraph.as_pointer() == graph
                assert json.loads(wm.mixar_graph_counts)[1] == counts[1] + 1
                assert fallback == wm.mixar_graph_fallback, (mode, direction, wm.mixar_graph_fallback)
        assert json.loads(wm.mixar_graph_counts)[1] - counts[1] <= 1
        assert state()[:3] == expected[:3], (mode, case, direction, state(), expected)
        states.append(state())
        mark('end')
    return states


@fresh_window
def mode_history(bpy, mode, active):
    """Walk from an unrelated memfile back through the real modeling operation."""
    import bmesh
    ctx = bpy.context
    wm = ctx.window_manager
    wm.mixar_per_tab_undo = True
    assert bpy.ops.ed.undo_push(message='Start') == {'FINISHED'}
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=2)
    ctx.object.name = "Held"
    ctx.view_layer.update()
    assert bpy.ops.ed.undo_push(message='Sphere') == {'FINISHED'}
    edit = mode == 'EDIT'
    assert bpy.ops.object.mode_set(mode='EDIT' if edit else 'SCULPT') == {'FINISHED'}
    ctx.view_layer.update()
    area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with ctx.temp_override(area=area, region=region):
        view = ctx.space_data.region_3d
        view.view_rotation = (1, 0, 0, 0)
        view.view_distance = 10
        view.update()
        if mode == 'DYNTOPO':
            ctx.tool_settings.sculpt.detail_type_method = 'CONSTANT'
            ctx.tool_settings.sculpt.constant_detail_resolution = 12
            assert bpy.ops.sculpt.dynamic_topology_toggle() == {'FINISHED'}
        assert wm.mixar_undo_push("Base", scene=ctx.scene)
        if edit:
            assert bpy.ops.transform.translate(value=(0, 0, 1)) == {'FINISHED'}
            assert bpy.ops.ed.undo_push(message='Edit') == {'FINISHED'}
            assert max(v.co.z for v in bmesh.from_edit_mesh(ctx.object.data).verts) == 3
        else:
            brush = ctx.tool_settings.sculpt.brush
            brush.strength = .8
            brush.size = 180
            points = []
            for i in range(6):
                pos = region.width / 2 + 5 * i, region.height / 2
                points.append(dict(name='', location=(0, 0, 2), mouse=pos, mouse_event=pos,
                                   pressure=1., size=100, time=float(i), is_start=i == 0,
                                   x_tilt=0., y_tilt=0.))
            assert bpy.ops.sculpt.brush_stroke('EXEC_DEFAULT', True, stroke=points,
                                               override_location=True) == {'FINISHED'}
    if not active:
        ctx.view_layer.objects.active = bpy.data.objects['Cube']
    ctx.view_layer.update()
    assert wm.mixar_undo_push("Flush", scene=ctx.scene)
    ctx.view_layer.update()
    assert wm.mixar_undo_push("Anchor", scene=ctx.scene)
    bpy.data.objects['Cube'].location.x = 5
    ctx.view_layer.update()
    assert wm.mixar_undo_push("After", scene=ctx.scene)

    def shape():
        ob = bpy.data.objects['Held']
        # Read through a private copy. Iterating RNA vertices detaches the
        # pinned position array and turns this into a mesh change.
        bm = bmesh.new(use_operators=False)
        try:
            bm.from_mesh(ob.data)
            return sorted(tuple(round(x, 5) for x in v.co) for v in bm.verts)
        finally:
            bm.free()

    changed = shape()
    assert max(v[2] for v in changed) > 2
    if mode == 'DYNTOPO':
        assert len(changed) != 482
    for direction, x in (('undo', 0), ('redo', 5), ('undo', 0)):
        assert getattr(bpy.ops.ed, direction)() == {'FINISHED'}
        row = next(r for r in json.loads(wm.mixar_undo_history)['steps'] if r['cursor'])
        assert row['translation_in_place'] and not row['declined'], (mode, active, row)
        assert bpy.data.objects['Cube'].location.x == x
        assert shape() == changed, (mode, active, len(shape()), len(changed))
    for _ in range(3):
        assert bpy.ops.ed.undo() == {'FINISHED'}
    step = next(s for s in json.loads(wm.mixar_undo_history)['steps'] if s['cursor'])
    assert step['name'] == 'Base', step
    assert len(shape()) == 482 and max(v[2] for v in shape()) == 2
    for _ in range(4):
        assert bpy.ops.ed.redo() == {'FINISHED'}
    assert bpy.data.objects['Cube'].location.x == 5
    assert shape() == changed, (mode, active, 'redo', len(shape()), len(changed))
    ctx.view_layer.objects.active = bpy.data.objects['Held']
    assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    assert shape() == changed, (mode, active, len(shape()), len(changed))
    print("MODE_HISTORY", mode, active, flush=True)


def verify_traces(lines):
    """Consume native records from the coverage child, including silent fast walks."""
    current = None
    walks = 0
    for line in lines:
        assert 'result=mismatch' not in line and 'result=invalid' not in line, line
        if line.startswith('PATCH_SESSION'):
            if current:
                mode, _, case, _, _ = current
                assert users == 1 and matched == int(mode != 'OBJECT'), current
                assert patches == int(case not in ('move', 'material_node')), current
                walks += 1
            fields = line.split()[1:]
            current = fields if fields[-1] == 'False' else None
            users = matched = patches = 0
        elif current and line.startswith('MIXAR_DEG result='):
            assert 'result=patch reason=ok' in line, (current, line)
            patches += 1
        elif current and line.startswith('UNDO_USERS '):
            assert 'errors=0' in line, (current, line)
            users += 1
        elif current and line.startswith('UNDO_SESSIONS '):
            assert line.strip() == 'UNDO_SESSIONS result=ok matched=1', (current, line)
            matched += 1
    assert walks == (1 + len(MODES)) * 4 * len(CASES), walks


def verify_coverage(binary):
    from pathlib import Path
    import tempfile
    from qa_child import captured
    with tempfile.TemporaryDirectory() as out:
        command = [binary, '-b', '--factory-startup', '--offline-mode', '--disable-autoexec',
                   '--python-exit-code', '1', '-P', str(Path(__file__).with_name("undo_coverage_e2e.py")),
                   '--', '--modes', '--out', out, '--objects', '16']
        env = dict(os.environ, MIXAR_UNDO_VERIFY='1', MIXAR_UNDO_VERIFY_USERS='1',
                   MIXAR_DEG_VERIFY='1', MIXAR_DEG_TRACE='1')
        child = captured(command, env, 'mode_coverage')
        assert child.returncode == 0, child.stdout[-3000:]
        verify_traces(child.stdout.splitlines())
        print("MODE_COVERAGE_OK", flush=True)
