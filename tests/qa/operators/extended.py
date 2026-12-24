# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Additional differential operations. All setup and redraws precede the timer."""
import os
import sys

PARENTS = {
    name + '_parent' + suffix: (mode, bool(suffix))
    for name, mode in [('vertex', 'VERTEX'), ('triangle', 'VERTEX_TRI'), ('lattice', 'LATTICE'),
                       ('armature', 'ARMATURE'), ('curve', 'CURVE'), ('object', 'OBJECT')]
    for suffix in ('', '_keep')
}

CASES = (
    'batch_scene', 'batch_active', 'rigid_delete', 'rigid_join', *PARENTS,
    'edit_indices', 'separate_loose', 'separate_material', 'separate_edit',
    'join_curve', 'join_armature', 'join_pencil', 'join_pencil_transformed', 'join_curves', 'join_points',
    'convert_curve', 'convert_meta', 'convert_meta_numbered', 'convert_mesh', 'convert_keep',
    'apply_modifiers', 'apply_shared', 'make_real', 'slots_clear', 'slots_unused',
    'slots_copy', 'slots_rna', 'local_remove', 'local_link', 'append_groups',
    'append_empty', 'append_mixed', 'append_mesh', 'append_rigid', 'outliner_delete', 'outliner_hierarchy',
)
LINKED = ('override_delete', 'override_cancel', 'outliner_mixed', 'outliner_override')
WINDOWED = {case for case in CASES + LINKED if case.startswith('outliner_')}
LIBRARY = {'append_groups', 'append_empty', 'append_mixed'} | set(LINKED)


def write_groups(data, root, targets):
    # Write an actual library with shared nested collections. Restore the
    # fixture before saving the common start file.
    groups = []
    for i, ob in enumerate(targets):
        group = data.collections.new(f'Branch{i:06}')
        group.objects.link(ob)
        groups.append(group)
    groups[0].children.link(groups[1])
    groups[2].children.link(groups[1])
    data.libraries.write(str(root / 'groups.blend'), set(groups))
    data.batch_remove(ids=groups)


def prepare(bpy, root, case, targets):
    c, d, ops = bpy.context, bpy.data, bpy.ops
    n = len(targets)
    original = targets

    def new(name, data=None):
        ob = d.objects.new(name, data)
        c.scene.collection.objects.link(ob)
        return ob

    def select(objects):
        ops.object.select_all(action='DESELECT')
        c.view_layer.update()
        for ob in objects:
            ob.select_set(True)
        c.view_layer.objects.active = objects[-1]
        c.view_layer.update()
        assert set(c.selected_objects) == set(objects)

    def checked(status):
        assert status == {'FINISHED'}, status
        return status

    def new_data():
        if case == 'join_armature':
            return d.armatures.new('Rig')
        if case == 'join_curves':
            curves = d.hair_curves.new('Strands')
            curves.add_curves([3])
            return curves
        if case == 'join_points':
            cloud = d.pointclouds.new('Sample')
            cloud.resize(3)
            return cloud
        if case.startswith('join_pencil'):
            pencil = d.grease_pencils.new('Ink')
            layer = pencil.layers.new('Lines', set_active=True)
            layer.frames.new(1).drawing.add_strokes([3])
            return pencil
        if case.startswith('convert_meta'):
            meta = d.metaballs.new('Blob')
            meta.elements.new()
            return meta
        curve = d.curves.new('Spline', 'CURVE')
        poly = curve.splines.new('POLY')
        poly.points.add(2)
        for index, pt in enumerate(poly.points):
            pt.co = (index, index % 2, 0, 1)
        return curve

    if case in PARENTS:
        parent_mode, keep = PARENTS[case]
        if parent_mode in ('VERTEX', 'VERTEX_TRI', 'OBJECT'):
            parent = targets[-1]
            children = targets[:-1]
        else:
            data = {'LATTICE': lambda: d.lattices.new('Cage'),
                    'ARMATURE': lambda: d.armatures.new('Rig'), 'CURVE': new_data}[parent_mode]()
            parent = new('Deformer', data)
            parent.location = (2, -1, 3)
            parent.rotation_euler.z = .375
            parent.scale = (1.25, 1.0, .75)
            children = targets
            if parent_mode == 'ARMATURE':
                select([parent])
                checked(ops.object.mode_set(mode='EDIT'))
                bone = data.edit_bones.new('Joint')
                bone.tail.z = 1
                checked(ops.object.mode_set(mode='OBJECT'))
            select([*children, parent])
        if keep:
            # Exercise children whose old parent has already changed in this loop.
            children[0].location.x += 1.75
            children[0].rotation_euler.y = .625

    if case.startswith('join_') or case in ('convert_curve', 'convert_meta', 'convert_meta_numbered'):
        targets = [new('Subject', new_data()) for _ in range(n)]
        for i, ob in enumerate(targets):
            ob.location.x = i * .25
            if case == 'join_pencil_transformed':
                ob.rotation_euler.z = .11 * i
                ob.scale.y = 1 + i / 16
                layer = ob.data.layers[0]
                drawing = layer.frames[0].drawing
                for j, point in enumerate(drawing.strokes[0].points):
                    point.position = (j * .5, i - j, .25)
                if i == 1:
                    layer.parent = targets[0]
        if case == 'convert_meta_numbered':
            # The first removal exposes an unselected basis with a lower suffix
            # than the remaining selected objects.
            for i, ob in enumerate(targets):
                ob.name = f'Family.{i + 2 if i else 1:03d}'
            successor = new('Family.002', new_data())
            c.view_layer.update()
        select(targets)
        if case == 'join_armature':
            checked(ops.object.mode_set(mode='EDIT'))
            for ob in targets:
                bone = ob.data.edit_bones.new('Joint')
                bone.tail.z = 1
            checked(ops.object.mode_set(mode='OBJECT'))
            for ob, target in zip(original, targets):
                constraint = ob.constraints.new('COPY_LOCATION')
                constraint.target, constraint.subtarget = target, 'Joint'
        if case in ('join_pencil', 'join_armature'):
            for ob, target in zip(original, targets):
                curve = ob.driver_add('scale', 1)
                variable = curve.driver.variables.new()
                variable.type = 'SINGLE_PROP'
                block = target if case == 'join_armature' else target.data
                block['weight'] = 1.0
                variable.targets[0].id_type = block.id_type
                variable.targets[0].id = block
                variable.targets[0].data_path = '["weight"]'
                curve.driver.expression = variable.name
        if case == 'convert_curve':
            new('Also uses curve', targets[0].data)
    if case.startswith('separate_'):
        mesh = d.meshes.new('Pieces')
        verts = [(i * 2 + x, y, 0) for i in range(n) for x, y in ((0, 0), (1, 0), (0, 1))]
        mesh.from_pydata(verts, [], [(i, i + 1, i + 2) for i in range(0, len(verts), 3)])
        for poly in mesh.polygons:
            mesh.materials.append(d.materials.new('Paint'))
            poly.material_index = poly.index
        mesh.update()
        ob = new('Split', mesh)
        ob.keyframe_insert('location', frame=1)
        ob.material_slots[1].link = 'OBJECT'
        ob.material_slots[1].material = mesh.materials[0]
        select([ob])
        if case == 'separate_edit':
            checked(ops.object.mode_set(mode='EDIT'))
            checked(ops.mesh.select_all(action='SELECT'))
    if case == 'make_real':
        source = d.collections.new('Instanced')
        for ob in original[:3]:
            source.objects.link(ob)
        targets = [new('Reference') for _ in range(n)]
        for ob in targets:
            ob.instance_type = 'COLLECTION'
            ob.instance_collection = source
        select(targets)
    if case.startswith('rigid_'):
        checked(ops.rigidbody.objects_add(type='ACTIVE'))
        assert all(ob.rigid_body for ob in targets)
        joint = new('Joint')
        select([joint])
        checked(ops.rigidbody.constraint_add())
        joint.rigid_body_constraint.object1 = targets[0]
        joint.rigid_body_constraint.object2 = targets[1]
        select(targets)
    if case in ('apply_modifiers', 'apply_shared', 'convert_mesh', 'convert_keep'):
        for ob in targets:
            if case == 'apply_modifiers' and (ob.data.users > 1 or ob.data.library):
                # The fixture includes an unselected mesh user in a different scene.
                ob.data = ob.data.copy()
            if case == 'apply_shared':
                ob.data = targets[0].data
            ob.modifiers.new('Thickness', 'SOLIDIFY')
    if case.startswith('slots_'):
        extra = d.materials.new('Extra')
        for ob in targets[:-1]:
            ob.data.materials.append(extra)
            ob.data.materials.append(extra)
        targets[0].material_slots[0].link = 'OBJECT'
        targets[0].material_slots[0].material = extra
    if case == 'edit_indices':
        for ob in targets:
            hook = ob.modifiers.new('Hook', 'HOOK')
            hook.object = new('Hook control')
            hook.vertex_indices_set([0, 1, 2])
            child = new('Vertex child')
            child.parent = ob
            child.parent_type = 'VERTEX'
            child.parent_vertices = (2, 0, 0)
    if case == 'batch_scene':
        scenes = [d.scenes.new('Disposable') for _ in range(n)]
        for scene in scenes:
            scene.collection.objects.link(targets[0])
    if case == 'batch_active':
        active = d.scenes.new('Disposable')
        c.window.scene = active
        assert c.scene == active
        if sys.large_scene_mode == 'bare':
            if 'At least one local scene must remain' not in (d.batch_remove.__doc__ or ''):
                raise RuntimeError('Candidate lacks guarded batch_remove')
            before = set(d.scenes), len(d.objects), targets[0].name
            try:
                d.batch_remove(ids=[targets[0], *d.scenes])
            except RuntimeError as error:
                assert 'local replacement' in str(error)
            else:
                raise AssertionError('Removed every local scene')
            assert before == (set(d.scenes), len(d.objects), targets[0].name)
            assert c.scene == active
    library = root / 'groups.blend'
    names = [f'Branch{i:06}' for i in range(n)]
    kind = 'Collection'
    if case in ('append_mesh', 'append_rigid'):
        if case == 'append_mesh':
            kind = 'Mesh'
            blocks = {ob.data for ob in targets}
        else:
            kind = 'Object'
            checked(ops.rigidbody.objects_add(type='ACTIVE'))
            assert all(ob.rigid_body for ob in targets)
            blocks = set(targets)
        names = sorted(block.name for block in blocks)
        library = root / f'{case}.blend'
        d.libraries.write(str(library), blocks)
    if case in LINKED or case == 'append_mixed':
        with d.libraries.load(str(library), link=True) as (_, dest):
            dest.collections = names[::2] if case == 'append_mixed' else names[:1]
        if case == 'append_mixed':
            # A local user keeps every other linked collection alive.
            for group in dest.collections:
                c.scene.collection.children.link(group)
        elif case == 'outliner_mixed':
            linked = dest.collections[0].objects[0]
            c.scene.collection.objects.link(linked)
            targets = targets + [linked]
            select(targets)
        else:
            group = dest.collections[0]
            c.scene.collection.children.link(group)
            c.view_layer.update()
            override = group.override_hierarchy_create(c.scene, c.view_layer, do_fully_editable=True)
            assert override.override_library and override.objects[0].override_library
            protected = override.objects[0]
            if protected not in set(c.scene.collection.objects):
                c.scene.collection.objects.link(protected)
            targets = [protected] if case == 'override_cancel' else targets + [protected]
            select(targets)
    if case.startswith('local_') or case in WINDOWED:
        view = next(a for a in c.screen.areas if a.type == 'VIEW_3D')
        view.spaces.active.use_local_collections = True
        assert view.spaces.active.use_local_collections
    if case in WINDOWED:
        area = next(a for a in c.screen.areas if a.type == 'OUTLINER')
        area.spaces.active.display_mode = 'VIEW_LAYER'
        area.spaces.active.use_sync_select = True
        if case != 'outliner_hierarchy':
            # A single row per view-layer base, including nested and multiply linked objects.
            space = area.spaces.active
            space.use_filter_collection = False
            space.use_filter_object = True
            space.use_filter_children = False
            space.use_filter_object_content = False
        if case == 'outliner_hierarchy':
            descendants = set()
            selected = set(targets)
            for ob in targets:
                child = new('Descendant')
                child.parent = ob
                leaf = new('Leaf')
                leaf.parent = child
                descendants.update((child.name, leaf.name))
            targets = [ob for ob in targets if ob.parent not in selected]
        select(targets)
        area.tag_redraw()
        region = next(r for r in area.regions if r.type == 'WINDOW')
        override_context = dict(window=c.window, area=area, region=region)

    def run_outliner():
        with c.temp_override(**override_context):
            return ops.outliner.delete(hierarchy=case in ('outliner_hierarchy', 'outliner_override'))

    def ready():
        if case not in WINDOWED:
            return True
        with c.temp_override(**override_context):
            actual = set(c.selected_ids)
        expected = set(targets)
        if actual == expected:
            return True
        # A rebuild can consume the selection tag before the new tree is drawn.
        # Re-tag the existing selection without changing the active object.
        targets[-1].select_set(True)
        area.tag_redraw()
        ready.delta = (sorted(ob.name_full for ob in expected - actual)[:8],
                       sorted(ob.name_full for ob in actual - expected)[:8])
        return False

    def edit():
        checked(ops.object.mode_set(mode='EDIT'))
        checked(ops.mesh.select_all(action='SELECT'))
        checked(ops.mesh.subdivide(number_cuts=1))
        return ops.object.mode_set(mode='OBJECT')

    def rna():
        mat = d.materials.new('Replacement')
        for ob in targets:
            ob.data.materials.clear()
            ob.data.materials.append(mat)
        return {'FINISHED'}

    def apply():
        return ops.object.modifier_apply(modifier='Thickness', use_selected_objects=True,
                                         single_user=case == 'apply_shared')

    def remove_scenes():
        if case == 'batch_scene':
            d.batch_remove(ids=scenes)
        elif sys.large_scene_mode == 'stock':
            d.scenes.remove(active)
        else:
            d.batch_remove(ids=[active])
        return {'FINISHED'}

    def append():
        return ops.wm.append(directory=str(library / kind) + os.sep, filename=names[0],
                             files=[{'name': name} for name in names],
                             instance_collections=case == 'append_empty', instance_object_data=case == 'append_mesh')

    c.view_layer.update()
    count, scene_count = len(d.objects), len(d.scenes)

    def verify():
        if case == 'separate_edit':
            checked(ops.object.mode_set(mode='OBJECT'))
        if case.startswith('separate_'):
            assert len(d.objects) == count + n - 1
        if case in WINDOWED or case.startswith('join_') or case.startswith('rigid_'):
            assert len(d.objects) < count
        if case in ('override_delete', 'override_cancel'):
            assert c.active_object == protected and set(c.selected_objects) == {protected}
            if case == 'override_cancel':
                assert len(d.objects) == count
            else:
                assert len(d.objects) < count
        if case == 'outliner_delete':
            assert len(d.objects) == count - n
        if case == 'outliner_hierarchy':
            assert descendants.isdisjoint(ob.name for ob in d.objects)
        if case == 'batch_scene':
            assert len(d.scenes) == scene_count - n
        if case == 'batch_active':
            assert len(d.scenes) == scene_count - 1 and c.window.scene == c.scene
            assert c.scene in set(d.scenes)
        if case in PARENTS:
            assert c.active_object == parent and all(ob.parent == parent for ob in children)
            if parent_mode == 'VERTEX_TRI':
                assert all(ob.parent_type == 'VERTEX_3' and len(set(ob.parent_vertices)) == 3
                           for ob in children)
            if parent_mode in ('ARMATURE', 'CURVE', 'LATTICE'):
                assert all(any(m.type == parent_mode and m.object == parent for m in ob.modifiers)
                           for ob in children)
        if case.startswith('join_pencil'):
            assert len(c.active_object.data.layers) == n
        if case.startswith('apply_'):
            assert not any(ob.modifiers.get('Thickness') for ob in targets)
        if case == 'convert_meta_numbered':
            assert successor in set(d.objects) and successor.type == 'META'
            assert any(ob.type == 'MESH' and ob.name.startswith('Family') for ob in c.scene.objects)
        if case == 'make_real':
            assert len(d.objects) > count
        if case in ('append_mesh', 'append_rigid'):
            assert len(d.objects) >= count + len(names)
            if case == 'append_rigid':
                assert sum(bool(ob.rigid_body) for ob in c.scene.rigidbody_world.collection.objects) >= n * 2
        elif case.startswith('append_'):
            assert any(group.name.startswith('Branch') and not group.library for group in d.collections)

    actions = dict(batch_scene=remove_scenes, batch_active=remove_scenes, rigid_delete=ops.object.delete,
                   rigid_join=ops.object.join, override_delete=ops.object.delete,
                   override_cancel=ops.object.delete,
                   edit_indices=edit, apply_modifiers=apply, apply_shared=apply,
                   make_real=lambda: ops.object.duplicates_make_real(use_base_parent=True, use_hierarchy=True),
                   slots_clear=ops.object.material_slot_remove_all,
                   slots_unused=ops.object.material_slot_remove_unused,
                   slots_copy=ops.object.material_slot_copy, slots_rna=rna,
                   local_remove=ops.collection.objects_remove_all,
                   local_link=lambda: ops.object.make_links_data(type='GROUPS'))
    if case in PARENTS:
        def action():
            return ops.object.parent_set(type=parent_mode, keep_transform=keep)
    elif case in WINDOWED:
        action = run_outliner
    elif case.startswith('join_'):
        action = ops.object.join
    elif case.startswith('convert_'):
        def action():
            return ops.object.convert(target='MESH', keep_original=case == 'convert_keep')
    elif case.startswith('separate_'):
        def action():
            return ops.mesh.separate(type='MATERIAL' if case == 'separate_material' else 'LOOSE')
    elif case.startswith('append_'):
        action = append
    else:
        action = actions[case]
    return action, ready, verify
