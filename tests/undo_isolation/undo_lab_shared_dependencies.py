# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise one-step removal of an entire parent chain and its independent users."""

import bpy

import undo_lab_shared_collection as lab


def copy_into(source, collection):
    copy = bpy.data.objects[source].copy()
    copy.data = copy.data.copy()
    collection.objects.link(copy)
    return copy


def link_from_author():
    """A genuine collection link still belongs to the receiving scene."""
    lab.setup(3, 'master_parent')
    local = bpy.data.collections.new('Local')
    lab.window().scene.collection.children.link(local)
    local.objects.link(bpy.data.objects['Original00'])
    lab.window().scene.collection.objects.unlink(bpy.data.objects['Original00'])
    lab.push("Private source collection")
    lab.window().scene = bpy.data.scenes['Observer']
    lab.push("Before receiving link")
    lab.window().scene = bpy.data.scenes['Author']
    before = lab.snapshot()
    bpy.data.scenes['Observer'].collection.objects.link(bpy.data.objects['Original00'])
    lab.push("Link object into another scene")
    lab.assert_author('Observer')
    after = lab.snapshot()
    assert after['Observer']['master'] == ['Original00']

    def walk(start, end):
        lab.window().scene = bpy.data.scenes['Observer']
        for direction, expected in [('undo', start), ('redo', end)]:
            with lab.context():
                assert getattr(bpy.ops.ed, direction)() == {'FINISHED'}
            assert lab.window().scene.name == 'Observer'
            lab.verify(expected)

    walk(before, after)
    lab.window().scene = bpy.data.scenes['Author']
    bpy.data.scenes['Observer'].collection.objects.unlink(bpy.data.objects['Original00'])
    lab.push("Unlink object from another scene")
    lab.assert_author('Observer')
    lab.verify(before)
    walk(after, before)
    return before


def reach(case):
    """Only a scene link or an orphan claim transfers a sole foreign gain."""
    lab.setup(3, 'master_parent')
    lab.window().scene = bpy.data.scenes['Observer']
    lab.push("Before cross-tab references")
    lab.window().scene = bpy.data.scenes['Author']
    private = bpy.data.objects['Original00']
    if case in {'parent', 'parent_with_orphan'}:
        if case == 'parent_with_orphan':
            bpy.data.collections.new('Detached').objects.link(private)
            lab.push("Orphan already points at the private parent")
        before = lab.snapshot()
        bpy.data.objects['Original01'].parent = private
        lab.push("Shared child points to a private parent")
        lab.assert_author()
        if case == 'parent_with_orphan':
            assert 'GRDetached' in lab.history()['steps'][0]['shared_names']
        after = lab.snapshot()
        assert after['Observer']['objects']['Original01']['parent'] == private.name
        assert private.name not in after['Observer']['objects']
        lab.press('undo')
        lab.verify(before)
        lab.press('redo')
        lab.verify(after)
        if case == 'parent_with_orphan':
            assert lab.names(bpy.data.collections['Detached'].objects) == ['Original00']
        return after

    if case == 'orphan':
        root = bpy.data.collections.new('Detached')
        shared_name = 'GRDetached'

        def attach(obj):
            root.objects.link(obj)

        def members():
            return lab.names(bpy.data.collections['Detached'].objects)
    elif case == 'orphan_object':
        root = bpy.data.objects.new('Detached', None)
        shared_name = 'OBDetached'

        def attach(obj):
            root[obj.name] = obj

        def members():
            return lab.names(bpy.data.objects['Detached'].values())
    else:
        raise ValueError(case)
    attach(private)
    lab.push("Orphan points into one scene")
    copy = copy_into(private.name, lab.window().scene.collection)
    lab.push("Add private object")
    attach(copy)
    lab.push("Orphan takes a second private reference")
    lab.assert_author()
    assert shared_name not in lab.history()['steps'][0]['shared_names']
    attach(bpy.data.objects['Anchor'])
    lab.push("Orphan points into both scenes")
    lab.assert_author('Observer')
    assert shared_name in lab.history()['steps'][0]['shared_names']
    protected = lab.snapshot()
    expected = ['Anchor', 'Original00', 'Original00.001']
    assert members() == expected
    lab.press('undo', 'CANCELLED')
    assert lab.snapshot() == protected and members() == expected
    lab.window().scene = bpy.data.scenes['Observer']
    with lab.context():
        assert bpy.ops.ed.undo.poll()
        assert bpy.ops.ed.undo() == {'CANCELLED'}
    assert lab.window().scene.name == 'Observer'
    assert lab.snapshot() == protected and members() == expected
    return protected


def redo_after_observer_work(action):
    """A new user or edit after undo must prevent replaying Delete."""
    lab.setup(3, 'dual_link' if action == 'redo_active' else 'master_parent')
    before = lab.snapshot()
    lab.duplicate()
    lab.edit(bpy.ops.object.parent_set, type='OBJECT', keep_transform=True)
    lab.assert_author()
    copies = lab.snapshot()
    assert copies['Observer']['objects']['Original01.001']['parent'] == 'Original00.001'
    lab.edit(bpy.ops.object.delete)
    lab.assert_author()
    lab.verify(dict(before, meshes=lab.snapshot()['meshes']))
    lab.press('undo')
    lab.verify(copies)
    observer = bpy.data.scenes['Observer']
    lab.window().scene = observer
    lab.push("Before observer work")
    parent = bpy.data.objects['Original00.001']
    if action == 'redo_active':
        observer.view_layers['Secondary'].objects.active = parent
    elif action == 'redo_new_child':
        obj = bpy.data.objects.new('Dependent', None)
        bpy.data.collections['Private'].objects.link(obj)
        obj.parent = parent
    elif action == 'redo_edit':
        bpy.data.objects['Original01.001'].location.z = 7
    else:
        raise ValueError(action)
    lab.push("Observer work after undo")
    lab.assert_author('Observer')
    lab.window().scene = bpy.data.scenes['Author']
    protected = lab.snapshot()
    lab.press('redo', 'CANCELLED')
    assert lab.snapshot() == protected
    return protected


def dependency(case):
    action = case.removeprefix('dependency_')
    if action.startswith('reach_'):
        return reach(action.removeprefix('reach_'))
    if action == 'link_from_author':
        return link_from_author()
    if action.startswith('redo_'):
        return redo_after_observer_work(action)

    # A single push removes the new data along with the objects on undo.
    # Ordinary Delete can leave orphan meshes in its destination memfile.
    lab.setup(8, 'two_observers')
    before = lab.snapshot()
    master = lab.window().scene.collection
    root = copy_into('Original00', master)
    parent = copy_into('Original01', master)
    parent.parent = root
    child = copy_into('Original03', lab.shared())
    child.parent = parent
    second = copy_into('Original04', bpy.data.collections['Second'])
    second.parent = parent
    if action == 'camera':
        camera = bpy.data.objects.new('View', bpy.data.cameras.new('Lens'))
        master.objects.link(camera)
        root.parent = camera
    lab.push("Duplicate parent chain and shared children")
    lab.assert_author()
    copies = lab.snapshot()
    for name, extra in [('Author', [root, parent, child, second]), ('Observer', [child]),
                        ('Witness', [second])]:
        expected = list(before[name]['objects']) + lab.names(extra)
        if action == 'camera' and name == 'Author':
            expected.append(camera.name)
        assert sorted(copies[name]['objects']) == sorted(expected), name
    if action == 'chain':
        lab.press('undo')
        lab.verify(before)
        lab.press('redo')
        lab.verify(copies)
        lab.press('undo')
        lab.verify(before)
        return before

    if action == 'redo':
        # Undo Delete, then give the observer its own use of the restored parent.
        for obj in lab.window().scene.objects:
            obj.select_set(obj.name.endswith('.001'), view_layer=lab.window().view_layer)
        lab.window().view_layer.objects.active = root
        lab.edit(bpy.ops.object.delete)
        lab.assert_author()
        assert lab.snapshot()['objects'] == before['objects']
        lab.press('undo')
        lab.verify(copies)
        root = bpy.data.objects['Original00.001']

    observer = bpy.data.scenes['Observer']
    lab.window().scene = observer
    lab.push("Before observer work")
    private = bpy.data.collections['Private']
    if action in {'child_edit', 'undone'}:
        child.location.z = 11
    elif action == 'parent_edit':
        root.location.z = 12
    elif action == 'mesh_edit':
        root.data.vertices[0].co.z = 5
        root.data.update()
    elif action == 'new_child':
        obj = bpy.data.objects.new('Dependent', None)
        private.objects.link(obj)
        obj.parent = parent
    elif action in {'parent', 'redo'}:
        bpy.data.objects['Anchor'].parent = root
    elif action == 'mesh_user':
        private.objects.link(bpy.data.objects.new('Independent', root.data))
    elif action == 'private_link':
        private.objects.link(parent)
    elif action == 'master_link':
        observer.collection.objects.link(child)
    elif action == 'camera':
        observer.camera = camera
        assert observer.camera == camera
    elif action == 'active':
        observer.view_layers['Secondary'].objects.active = child
    else:
        raise ValueError(case)
    lab.push("Observer work")
    lab.assert_author('Observer')
    if action == 'undone':
        with lab.context():
            assert bpy.ops.ed.undo() == {'FINISHED'}
        assert bpy.data.objects['Original03.001'].location.z == 0
    lab.window().scene = bpy.data.scenes['Author']
    protected = lab.snapshot()
    lab.press('redo' if action == 'redo' else 'undo', 'CANCELLED')
    assert lab.snapshot() == protected
    return protected
