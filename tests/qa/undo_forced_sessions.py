# SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Walk forced checkpoints with the session owner active and inactive."""
import json
import sys


def exercise(bpy, kind, active, exit_at=3):
    import bmesh
    ctx = bpy.context
    wm = ctx.window_manager
    wm.mixar_per_tab_undo = True
    assert bpy.ops.ed.undo_push(message="Initial") == {'FINISHED'}
    if kind == 'ARMATURE':
        bpy.ops.object.armature_add()
    if kind in {'LATTICE', 'FONT'}:
        bpy.ops.object.add(type=kind)
    if kind == 'META':
        bpy.ops.object.metaball_add()
    if kind == 'CURVE':
        bpy.ops.curve.primitive_bezier_curve_add()
    if kind == 'SCULPT':
        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=2)
    name = ctx.object.name
    mode = 'EDIT' if kind in {'MESH', 'ARMATURE', 'CURVE', 'META', 'LATTICE', 'FONT'} else kind
    assert bpy.ops.object.mode_set(mode=mode) == {'FINISHED'}
    if kind == 'SCULPT':
        view = ctx.space_data.region_3d
        view.view_rotation = (1, 0, 0, 0)
        view.view_distance = 10
        view.update()
        ctx.tool_settings.sculpt.brush.strength = .6
        ctx.tool_settings.sculpt.brush.size = 180

    def owner():
        return bpy.data.objects[name]

    def read(edit=True):
        data = owner().data
        if kind == 'MESH':
            if edit:
                bm = bmesh.from_edit_mesh(data)
                bm.verts.ensure_lookup_table()
                return bm.verts[0].co.x
            return data.vertices[0].co.x
        if kind == 'FONT':
            return data.body
        if kind == 'LATTICE':
            return data.points[0].co_deform.x
        if kind == 'META':
            return data.elements[0].co.x
        if kind == 'ARMATURE':
            return data.edit_bones[0].tail.z if edit else data.bones[0].tail_local.z
        if kind == 'CURVE':
            return data.splines[0].bezier_points[0].co.x
        bm = bmesh.new()
        bm.from_mesh(data)
        result = tuple(tuple(v.co) for v in bm.verts)
        bm.free()
        return result

    def change():
        data = owner().data
        if kind == 'MESH':
            bm = bmesh.from_edit_mesh(data)
            bm.verts.ensure_lookup_table()
            bm.verts[0].co.x += 1
            bmesh.update_edit_mesh(data)
        elif kind == 'LATTICE':
            data.points[0].co_deform.x += 1
        elif kind == 'META':
            data.elements[0].co.x += 1
        elif kind == 'FONT':
            assert bpy.ops.font.text_insert(text='x') == {'FINISHED'}
        elif kind == 'ARMATURE':
            data.edit_bones[0].tail.z += 1
        elif kind == 'CURVE':
            data.splines[0].bezier_points[0].co.x += 1
        else:
            region = ctx.region
            stroke = []
            for i in range(6):
                pos = region.width / 2 + 5 * i, region.height / 2
                stroke.append(dict(name='', location=(0, 0, 2), mouse=pos, mouse_event=pos,
                                   pressure=1., size=100, time=float(i), is_start=i == 0,
                                   x_tilt=0., y_tilt=0.))
            assert bpy.ops.sculpt.brush_stroke('EXEC_DEFAULT', False, stroke=stroke,
                                               override_location=True) == {'FINISHED'}

    def push(label):
        ctx.view_layer.objects.active = owner() if active else bpy.data.objects['Light']
        assert wm.mixar_undo_push(label, scene=ctx.scene)
        assert owner().mode == mode
        return read(), bpy.data.objects['Light'].location.x

    values = [push("Start")]
    for label in ("A", "B"):
        if kind in {'SCULPT', 'FONT'}:
            ctx.view_layer.objects.active = owner()
        change()
        values.append(push(label))
        assert values[-1] != values[-2], (kind, label)
    bpy.data.objects['Light'].location.x += 1
    ctx.view_layer.update()
    graph = ctx.view_layer.depsgraph.as_pointer()
    wm.mixar_graph_watch()
    before = json.loads(wm.mixar_graph_counts)[1]
    print('CLEAN_PUSH', kind, file=sys.stderr, flush=True)
    values.append(push("C"))
    ctx.view_layer.update()
    assert graph and ctx.view_layer.depsgraph.as_pointer() == graph
    assert json.loads(wm.mixar_graph_counts)[1] == before, kind
    print('CLEAN_END', file=sys.stderr, flush=True)
    if kind == 'MESH':
        assert [x for x, _ in values] == [1, 2, 3, 3]
    for direction, indices in [('undo', (2, 1, 0)), ('redo', (1, 2, 3))]:
        for index in indices:
            assert getattr(bpy.ops.ed, direction)() == {'FINISHED'}
            row = next(r for r in json.loads(wm.mixar_undo_history)['steps'] if r['cursor'])
            actual = read(), bpy.data.objects['Light'].location.x
            print('CHECKPOINT', kind, active, direction, index, row['name'], owner().mode,
                  row['declined'], str(actual)[:50], file=sys.stderr, flush=True)
            assert owner().mode == mode and actual == values[index], (kind, direction, index)
            assert row['name'] == ('Start', 'A', 'B', 'C')[index]
            if direction == 'undo' and index == 2:
                if kind in {'ARMATURE', 'CURVE'} and row['declined'] == 'mode session':
                    # Conversion can relocate the private bones or splines.
                    code = 'AR' if kind == 'ARMATURE' else 'CU'
                    assert row['read_types'][code] == 1 and not row['live_batch'], row
                elif kind in {'MESH', 'ARMATURE'}:
                    assert row['translation_in_place'] and not row['declined'], row
            if (direction, index) not in {('undo', 2), ('redo', 3)}:
                assert not row['translation_in_place'] and not row['live_batch'], row
    for index in reversed(range(exit_at, 3)):
        assert bpy.ops.ed.undo() == {'FINISHED'}
        assert owner().mode == mode and read() == values[index][0]
    ctx.view_layer.objects.active = owner()
    assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    assert read(False) == values[exit_at][0], kind


def mutations(bpy, case):
    import bmesh
    ctx = bpy.context
    wm = ctx.window_manager
    wm.mixar_per_tab_undo = True
    assert bpy.ops.ed.undo_push(message='Initial') == {'FINISHED'}
    rig = case in {'add', 'remove', 'roll'}
    if rig:
        bpy.ops.object.armature_add()
    if case == 'material':
        for slot in ('A', 'B'):
            ctx.object.data.materials.append(bpy.data.materials.new(slot))
        ctx.object.active_material_index = 1
    if case == 'group':
        ctx.object.vertex_groups.new(name='Group')
        ctx.scene.tool_settings.vertex_group_weight = .625
    if case == 'key':
        ctx.object.shape_key_add(name='Basis')
        ctx.object.shape_key_add(name='Key')
        ctx.object.active_shape_key_index = 1
    if case == 'foreign':
        other = bpy.data.scenes.new('Other')
        scene = ctx.scene
    name = ctx.object.name

    def data():
        return bpy.data.objects[name].data

    def value(edit):
        if rig:
            bones = data().edit_bones if edit else data().bones
            if case == 'roll':
                if edit:
                    return round(bones[0].roll, 4)
                matrix = bones[0].matrix_local.to_3x3()
                return round(bpy.types.Bone.AxisRollFromMatrix(matrix)[1], 4)
            return len(bones)
        if edit:
            bm = bmesh.from_edit_mesh(data())
            if case == 'material':
                return tuple(f.material_index for f in bm.faces)
            if case == 'group':
                layer = bm.verts.layers.deform.active
                return next(iter(bm.verts))[layer].get(0, 0) if layer else 0
            if case == 'operator':
                return len(bm.verts)
            return next(iter(bm.verts)).co.x
        if case == 'material':
            return tuple(f.material_index for f in data().polygons)
        if case == 'group':
            return data().vertices[0].groups[0].weight
        if case == 'key':
            return data().shape_keys.key_blocks[1].data[0].co.x
        return len(data().vertices) if case == 'operator' else data().vertices[0].co.x

    assert bpy.ops.object.mode_set(mode='EDIT') == {'FINISHED'}
    if case == 'remove':
        extra = data().edit_bones.new('Extra')
        extra.tail = (1, 1, 1)
    assert wm.mixar_undo_push('Before', scene=ctx.scene)
    before = value(True)
    if case == 'remove':
        data().edit_bones.remove(extra)
    elif case == 'add':
        data().edit_bones.new('Extra').tail = (1, 1, 1)
    elif case == 'roll':
        data().edit_bones[0].roll = .375
    elif case == 'operator':
        assert bpy.ops.mesh.subdivide() == {'FINISHED'}
    elif case == 'material':
        assert bpy.ops.object.material_slot_assign() == {'FINISHED'}
    elif case == 'group':
        assert bpy.ops.object.vertex_group_assign() == {'FINISHED'}
    elif case == 'key':
        assert bpy.ops.transform.translate(value=(1, 0, 0)) == {'FINISHED'}
    elif case == 'foreign':
        bm = bmesh.from_edit_mesh(data())
        next(iter(bm.verts)).co.x += 1
        bmesh.update_edit_mesh(data())
        ctx.window.scene = other
        other.frame_end += 1
        assert bpy.ops.ed.undo_push(message='Other') == {'FINISHED'}
        row = next(r for r in json.loads(wm.mixar_undo_history)['steps'] if r['name'] == 'Other')
        assert row['memfile'] and row['tab_uid'] == other.session_uid
        ctx.window.scene = scene
    else:
        bpy.data.objects['Light'].location.x += 1
    after = value(True)
    assert case == 'pending' or before != after, case
    assert wm.mixar_undo_push('After', scene=ctx.scene)
    if case == 'pending':
        bm = bmesh.from_edit_mesh(data())
        next(iter(bm.verts)).co.x += 4
        bmesh.update_edit_mesh(data())
    for redo, op in enumerate((bpy.ops.ed.undo, bpy.ops.ed.redo)):
        assert op() == {'FINISHED'}
        assert bpy.data.objects[name].mode == 'EDIT', case
        assert value(True) == (after if redo else before), (case, redo, value(True), before, after)
        if not redo and case == 'pending':
            row = next(r for r in json.loads(wm.mixar_undo_history)['steps'] if r['cursor'])
            assert row['declined'] == 'mode session' and not row['live_batch'], row
    assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    assert value(False) == after, (case, value(False), after)
    print('MUTATION_OK', case, flush=True)


def run(bpy, fresh):
    for case in ('remove', 'operator', 'pending', 'add', 'material', 'group', 'key', 'roll', 'foreign'):
        fresh(mutations)(bpy, case)
    for kind in ('MESH', 'ARMATURE', 'CURVE', 'SCULPT', 'LATTICE', 'META', 'FONT'):
        for active in (True, False):
            fresh(exercise)(bpy, kind, active, 3 if active else 1)
            print("FORCED_OK", kind, active, flush=True)
