# SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check both reader destinations after the initial session proof."""
import json
import os
import sys
from unittest.mock import patch


def cursor(wm):
    return next(r for r in json.loads(wm.mixar_undo_history)['steps'] if r['cursor'])


def begin(bpy, api, mode, active):
    ctx = bpy.context
    wm = ctx.window_manager
    wm.mixar_per_tab_undo = True
    ctx.object.name = 'Subject'
    assert bpy.ops.ed.undo_push(message='Start') == {'FINISHED'}
    if mode == 'ARMATURE':
        bpy.ops.object.armature_add()
    elif mode == 'CURVE':
        bpy.ops.curve.primitive_bezier_curve_add()
    else:
        return wm, api['setup'](bpy, mode, active)
    ctx.object.name = 'Bystander'
    assert bpy.ops.object.mode_set(mode='EDIT') == {'FINISHED'}
    ctx.view_layer.update()
    return wm, ctx.object


def reader(bpy, api, mode, batch, reference):
    ctx = bpy.context
    wm, ob = begin(bpy, api, mode, True)
    initial_mode = ob.mode
    # Use ordinary pushes for the unchanged pair. A forced conversion can
    # replace private bone and spline allocations even with identical values.
    small_edit = mode in {'ARMATURE', 'CURVE'}
    if small_edit:
        ctx.view_layer.objects.active = bpy.data.objects['Subject']
        assert wm.mixar_undo_push('Flush', scene=ctx.scene)

    def push(label):
        if small_edit:
            assert bpy.ops.ed.undo_push(message=label) == {'FINISHED'}
            assert cursor(wm)['memfile']
        else:
            assert wm.mixar_undo_push(label, scene=ctx.scene)

    if mode == 'EDIT':
        # An object-mode user must not free the retained edit mesh.
        ctx.scene.collection.objects.link(bpy.data.objects.new('Shared', ob.data))
    ctx.view_layer.update()
    push('Before')
    if batch:
        bpy.data.objects['Subject'].color[0] = .125
    else:
        ctx.scene.collection.objects.link(bpy.data.objects.new('Added', bpy.data.cameras.new('Lens')))
    ctx.view_layer.update()
    push('After')
    if mode == 'EDIT':
        import bmesh
        held = bmesh.from_edit_mesh(ob.data)
        if batch:
            next(iter(held.verts)).co.z = 9
    result = []
    for direction in ('undo', 'redo'):
        print('READER_STEP', mode, batch, reference, direction, file=sys.stderr, flush=True)
        assert getattr(bpy.ops.ed, direction)() == {'FINISHED'}
        row = cursor(wm)
        item = bpy.data.objects['Bystander']
        if not reference:
            assert not row['translation_in_place'] and row['live_batch'] == batch, row
            if batch:
                assert item == ob and item.mode == initial_mode and row['declined'], row
            elif direction == 'undo':
                assert row['declined'] == 'membership' and row['last_reused'] > 0, row
        if mode in {'EDIT', 'CURVE', 'ARMATURE'}:
            assert (item.mode == 'EDIT') == item.data.is_editmode, (mode, item.mode)
            assert item.data.is_editmode == (batch or not small_edit)
        if mode == 'EDIT':
            assert held.is_valid == batch
            if batch:
                assert max(v.co.z for v in held.verts) == 9
        result.append((item.mode, item.use_dynamic_topology_sculpting,
                       'Added' in bpy.data.objects, bpy.data.objects['Subject'].color[0]))
        print('READER_END', file=sys.stderr, flush=True)
    if batch and mode == 'EDIT':
        assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
        assert max(v.co.z for v in item.data.vertices) == 9
    return result


def reload_canvas(bpy, api):
    wm, ob = begin(bpy, api, 'TEXTURE_PAINT', True)
    ctx = bpy.context
    paint = ctx.tool_settings.image_paint
    paint.mode = 'IMAGE'
    image = bpy.data.images.new('Canvas', width=8, height=8)
    paint.canvas = image
    ctx.view_layer.update()
    assert wm.mixar_undo_push('Canvas', scene=ctx.scene)
    assert wm.mixar_undo_push('Before', scene=ctx.scene)
    # Assigning the same source signals a reload with unchanged image DNA.
    image.filepath = image.filepath
    bpy.data.objects['Subject'].location.x += 1
    ctx.view_layer.update()
    assert wm.mixar_undo_push('After', scene=ctx.scene)
    for direction in ('undo', 'redo'):
        assert getattr(bpy.ops.ed, direction)() == {'FINISHED'}
        row = cursor(wm)
        assert row['declined'] == 'mode session' and not row['live_batch'], row
        assert row['read_types'].get('IM', 0) and not row['translation_in_place'], row
        assert ctx.tool_settings.image_paint.canvas == bpy.data.images['Canvas']
        assert bpy.data.objects['Bystander'].mode == 'TEXTURE_PAINT'
    print('CANVAS_RELOAD_OK', flush=True)


def measure_links(bpy, wm, allowed):
    ctx = bpy.context
    ctx.view_layer.update()
    assert wm.mixar_undo_push('Before', scene=ctx.scene)
    bpy.data.objects['Subject'].location.x += 1
    ctx.view_layer.update()
    assert wm.mixar_undo_push('After', scene=ctx.scene)
    for op in (bpy.ops.ed.undo, bpy.ops.ed.redo):
        assert op() == {'FINISHED'}
        row = cursor(wm)
        if allowed:
            assert row['translation_in_place'] and not row['declined'], row
        else:
            assert row['declined'] == 'mode session' and not row['live_batch'], row


def bounded_inputs(bpy, api, limit):
    wm, ob = begin(bpy, api, 'EDIT', True)
    ctx = bpy.context
    group = bpy.data.collections.new('Inputs')
    ob['inputs'] = group
    ob['repeat'] = group
    for _ in range(limit - 1):
        group.objects.link(bpy.data.objects.new('Member', None))
    # A second session with a disjoint input must have its own budget.
    ctx.view_layer.objects.active = bpy.data.objects['Subject']
    second = api['setup'](bpy, 'EDIT', True)
    second['additional'] = bpy.data.collections.new('Other')
    assert ob != second and ob.mode == second.mode == 'EDIT'
    print('BOUNDARY', limit, file=sys.stderr, flush=True)
    measure_links(bpy, wm, limit == 2048)
    print('BOUNDARY_END', file=sys.stderr, flush=True)


def rig_links(bpy, api):
    wm, rig = begin(bpy, api, 'ARMATURE', True)
    for i in range(127):
        bone = rig.data.edit_bones.new('Control')
        bone.head, bone.tail = (0, i, 0), (0, i, 1)
    assert bpy.ops.object.mode_set(mode='POSE') == {'FINISHED'}
    shapes = []
    for i in range(16):
        shape = bpy.data.objects.new('Shape', bpy.data.meshes.new('Display'))
        shapes.append(shape)
    for i, bone in enumerate(rig.pose.bones):
        bone.custom_shape = shapes[i % len(shapes)]
        bone.constraints.new('COPY_LOCATION').target = bpy.data.objects['Light']
        bone.constraints.new('COPY_ROTATION').target = bpy.data.objects['Camera']
    print('RIG_LINKS', file=sys.stderr, flush=True)
    measure_links(bpy, wm, True)
    print('RIG_END', file=sys.stderr, flush=True)


def strokes(bpy):
    ctx = bpy.context
    wm = ctx.window_manager
    wm.mixar_per_tab_undo = True
    first = ctx.object
    assert bpy.ops.ed.undo_push(message='Start') == {'FINISHED'}
    bpy.ops.mesh.primitive_cube_add(location=(4, 0, 0))
    second = ctx.object
    for ob in (first, second):
        ctx.view_layer.objects.active = ob
        assert bpy.ops.object.mode_set(mode='SCULPT') == {'FINISHED'}
    ctx.view_layer.update()
    assert wm.mixar_undo_push('Before', scene=ctx.scene)

    def mask(ob):
        attr = ob.data.attributes.get('.sculpt_mask')
        return attr.data[0].value if attr else 0

    for ob, value in ((first, .25), (second, .5), (first, .75)):
        ctx.view_layer.objects.active = ob
        assert bpy.ops.paint.mask_flood_fill('EXEC_DEFAULT', True, value=value) == {'FINISHED'}
    assert (mask(first), mask(second)) == (.75, .5)
    ctx.view_layer.objects.active = bpy.data.objects['Camera']
    first.name = 'Renamed'
    for direction, expected in [('undo', (.25, .5)), ('undo', (.25, 0)),
                                ('redo', (.25, .5)), ('redo', (.75, .5))]:
        assert getattr(bpy.ops.ed, direction)() == {'FINISHED'}
        assert ctx.view_layer.objects.active == bpy.data.objects['Camera']
        assert (mask(first), mask(second)) == expected, (direction, mask(first), mask(second))
    ctx.view_layer.objects.active = first
    assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    ctx.view_layer.objects.active = second
    for op, expected in ((bpy.ops.ed.undo, .25), (bpy.ops.ed.redo, .75)):
        assert op() == {'FINISHED'}
        assert ctx.view_layer.objects.active == second and second.mode == 'SCULPT'
        assert first.mode == 'OBJECT' and mask(first) == expected
    # Unlink the owner without deleting it. A skipped undo must leave
    # the delta applied, including after the owner becomes accessible.
    collection = first.users_collection[0]
    collection.objects.unlink(first)
    ctx.view_layer.update()
    assert bpy.ops.ed.undo() == {'FINISHED'}
    def latest():
        return next(r for r in json.loads(wm.mixar_undo_history)['steps'] if r['type'] == 'SCULPT')
    assert latest()['applied'] and mask(first) == .75
    # The inaccessible latest stroke must not trap the other owner's mask.
    assert bpy.ops.ed.undo() == {'FINISHED'}
    assert latest()['applied'] and (mask(first), mask(second)) == (.75, 0)
    assert bpy.ops.ed.redo() == {'FINISHED'}
    assert latest()['applied'] and (mask(first), mask(second)) == (.75, .5)
    collection.objects.link(first)
    ctx.view_layer.update()
    assert bpy.ops.ed.redo() == {'FINISHED'}
    assert latest()['applied'] and mask(first) == .75
    assert bpy.ops.ed.undo() == {'FINISHED'}
    assert not latest()['applied'] and mask(first) == .25
    collection.objects.unlink(first)
    ctx.view_layer.update()
    assert bpy.ops.ed.redo() == {'FINISHED'}
    assert not latest()['applied'] and mask(first) == .25
    collection.objects.link(first)
    ctx.view_layer.update()
    assert bpy.ops.ed.undo() == {'FINISHED'}
    assert not latest()['applied'] and mask(first) == .25
    print('TWO_SCULPT_OWNERS_OK', flush=True)


def topology(bpy):
    ctx = bpy.context
    wm = ctx.window_manager
    wm.mixar_per_tab_undo = True
    assert bpy.ops.ed.undo_push(message='Start') == {'FINISHED'}
    assert bpy.ops.object.mode_set(mode='SCULPT') == {'FINISHED'}
    assert wm.mixar_undo_push('Before', scene=ctx.scene)
    for enabled in (True, False):
        assert bpy.ops.sculpt.dynamic_topology_toggle('EXEC_DEFAULT', True) == {'FINISHED'}
        assert ctx.object.use_dynamic_topology_sculpting == enabled
    assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    ctx.view_layer.objects.active = bpy.data.objects['Camera']
    def history():
        return [(s['name'], s['type']) for s in json.loads(wm.mixar_undo_history)['steps']]

    steps = history()
    assert bpy.ops.ed.undo() == {'FINISHED'}
    assert history() == steps
    owner = bpy.data.objects['Cube']
    assert ctx.object.type == 'CAMERA'
    assert owner.mode == 'SCULPT' and owner.use_dynamic_topology_sculpting
    assert wm.mixar_undo_push('Next', scene=ctx.scene)
    assert cursor(wm)['name'] == 'Next' and cursor(wm)['memfile']
    assert owner.use_dynamic_topology_sculpting
    print('TOPOLOGY_REPLAY_OK', flush=True)



def run(bpy, api):
    fresh = api['fresh_window']
    for mode in (*api['MODES'], 'ARMATURE', 'CURVE'):
        with patch.dict(os.environ, MIXAR_UNDO_REFERENCE='1', MIXAR_UNDO_SERIAL='1'):
            expected = fresh(reader)(bpy, api, mode, False, True)
        assert fresh(reader)(bpy, api, mode, False, False) == expected, mode
        fresh(reader)(bpy, api, mode, True, False)
    fresh(reload_canvas)(bpy, api)
    for limit in (2048, 2049):
        fresh(bounded_inputs)(bpy, api, limit)
    fresh(rig_links)(bpy, api)
    fresh(strokes)(bpy)
    fresh(topology)(bpy)
