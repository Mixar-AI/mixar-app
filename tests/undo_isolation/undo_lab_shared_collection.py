# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared membership must follow its author while retained users stay valid."""

from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from undo_lab_core import fingerprint_tab, history


def window():
    windows = bpy.data.window_managers[0].windows
    if bpy.app.background:
        return windows[0]
    return next(w for w in windows if any(a.type == 'VIEW_3D' for a in w.screen.areas))


def context():
    w = window()
    if bpy.app.background:
        return bpy.context.temp_override(window=w, screen=w.screen)
    area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return bpy.context.temp_override(window=w, area=area, region=region)


def push(label):
    with context():
        assert bpy.ops.ed.undo_push(message=label) == {'FINISHED'}


def edit(operator, **kwargs):
    with context():
        assert operator("EXEC_DEFAULT", True, **kwargs) == {'FINISHED'}


def observers():
    return sorted(scene.name for scene in bpy.data.scenes if scene.name != 'Author')


def observer_selection():
    return {(name, layer.name, obj.session_uid): obj.select_get(view_layer=layer)
            for name in observers() for layer in bpy.data.scenes[name].view_layers
            for obj in layer.objects}


def assert_author(name='Author'):
    top = history()['steps'][0]
    assert top['tab_uid'] == top['author_uid'] == bpy.data.scenes[name].session_uid, top


def press(direction, result='FINISHED'):
    before = observer_selection()
    with context():
        op = getattr(bpy.ops.ed, direction)
        assert op.poll(), direction
        got = op()
        assert got == {result}, (direction, got, result)
    assert window().scene.name == 'Author'
    # New bases can inherit selection from the object. Surviving bases keep
    # the observer's own selection, even across changes to the object.
    after = observer_selection()
    for key in before.keys() & after.keys():
        assert before[key] == after[key], (direction, key)


def shared():
    return bpy.data.collections['Common']


def member(name, x=0):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.materials.append(bpy.data.materials['Surface'])
    obj = bpy.data.objects.new(name, mesh)
    obj.location.x = x
    shared().objects.link(obj)
    return obj


def setup(count, layout='churn'):
    if not __debug__ or bpy.data.filepath:
        raise RuntimeError("This probe needs assertions and factory startup")
    bpy.context.preferences.edit.undo_steps = 64
    bpy.context.window_manager.mixar_per_tab_undo = True
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    a = window().scene
    a.name = 'Author'
    b = bpy.data.scenes.new('Observer')
    common = bpy.data.collections.new('Common')
    a.collection.children.link(common)
    b.collection.children.link(common)
    bpy.data.materials.new('Surface')
    if layout == 'two_observers':
        witness = bpy.data.scenes.new('Witness')
        second = bpy.data.collections.new('Second')
        a.collection.children.link(second)
        witness.collection.children.link(second)
    for index in range(count):
        obj = member(f'Original{index:02}', (index % 8 - 4) * 1.2)
        obj.location.y = index // 8 - 2
        if layout == 'two_observers' and index >= count // 2:
            second.objects.link(obj)
            common.objects.unlink(obj)
        elif layout != 'churn' and index < (3 if layout == 'two_observers' else 1):
            a.collection.objects.link(obj)
            if layout != 'dual_link':
                common.objects.unlink(obj)
            if layout == 'master_parent':
                obj.data.materials.clear()
            elif layout == 'parent_material':
                obj.data.materials[0] = bpy.data.materials.new('Parent surface')
    if count != 40:
        private = bpy.data.collections.new('Private')
        b.collection.children.link(private)
        anchor = bpy.data.objects.new('Anchor', None)
        private.objects.link(anchor)
        b.view_layers.new('Secondary')
        for layer in b.view_layers:
            layer.objects.active = anchor
            anchor.select_set(True, view_layer=layer)
    push("Both tabs link one collection")
    push("Before membership edit")


def names(items):
    return sorted(item.name for item in items)


def snapshot():
    """Read collection caches and every layer, including hidden observers."""
    result = {}
    for name in ['Author', *observers()]:
        scene = bpy.data.scenes[name]
        state = fingerprint_tab(scene)
        expected = sorted(state['objects'])
        assert names(scene.objects) == names(scene.collection.all_objects) == expected
        layers = {}
        for layer in scene.view_layers:
            assert names(layer.objects) == expected, (name, layer.name, expected, names(layer.objects))
            active = layer.objects.active
            assert not active or active.name in expected
            selected = sorted(o.name for o in layer.objects if o.select_get(view_layer=layer))
            layers[layer.name] = (active.name if active else None, selected)
        state.update(layers=layers, camera=scene.camera.name if scene.camera else None)
        state['master'] = names(scene.collection.objects)
        if name == 'Observer':
            private = bpy.data.collections.get('Private')
            state['private'] = names(private.objects) if private else []
        result[name] = state
    result['members'] = names(shared().objects)
    if 'Witness' in result:
        result['second'] = names(bpy.data.collections['Second'].objects)
    result['objects'] = names(bpy.data.objects)
    result['meshes'] = sorted((m.name, m.session_uid) for m in bpy.data.meshes)
    result['material'] = bpy.data.materials['Surface'].session_uid
    return result


def invariant(state, name='Observer'):
    """Project away the shared members, retaining private data and all active bases."""
    observer = state[name]
    members = set(state['members' if name == 'Observer' else 'second'])
    private = {k: v for k, v in observer['objects'].items() if k not in members}
    layers = {k: (active, sorted(set(selected) - members))
              for k, (active, selected) in observer['layers'].items()}
    return dict(observer, objects=private, layers=layers)


def verify(expected):
    got = snapshot()
    for key in ('members', 'objects', 'meshes', 'material'):
        assert got[key] == expected[key], (key, got[key], expected[key])
    assert got.keys() == expected.keys()
    if 'second' in expected:
        assert got['second'] == expected['second']
    for key in ('objects', 'master'):
        assert got['Author'][key] == expected['Author'][key], key
    for name in observers():
        before = expected[name]
        after = got[name]
        for key in before.keys() - {'layers'}:
            assert after[key] == before[key], (name, key, after[key], before[key])
        assert invariant(got, name) == invariant(expected, name)


def show_observer(expected, name='Observer'):
    window().scene = bpy.data.scenes[name]
    with context():
        graph = bpy.context.evaluated_depsgraph_get()
        graph.update()
        assert graph.scene_eval.original == window().scene
        objects = expected[name]['objects']
        assert names(graph.objects) == sorted(objects)
        for obj in graph.objects:
            assert obj.original.session_uid == objects[obj.name]['uid']
            if obj.type == 'MESH':
                assert len(obj.data.vertices) == 3
                materials = objects[obj.name]['materials']
                assert [m.original.name for m in obj.data.materials] == materials
                if materials == ['Surface']:
                    assert obj.data.materials[0].original.session_uid == expected['material']
    verify(expected)


def duplicate(active='Original00'):
    view = window().view_layer
    for obj in window().scene.objects:
        assert obj.visible_get(view_layer=view)
        obj.select_set(True, view_layer=view)
    view.objects.active = bpy.data.objects[active]
    edit(bpy.ops.object.duplicate, linked=False)
    assert_author()
    assert window().view_layer.objects.active.name == active + '.001'
    for name in names(window().scene.objects):
        if name.endswith('.001'):
            obj = bpy.data.objects[name]
            source = bpy.data.objects[name[:-4]]
            assert obj.data != source.data
            assert list(obj.data.materials) == list(source.data.materials)


def delete_original(remove_mesh):
    obj = bpy.data.objects['Original00']
    mesh_name = obj.data.name
    layer = window().view_layer
    obj.select_set(True, view_layer=layer)
    layer.objects.active = obj
    if remove_mesh:
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(bpy.data.meshes[mesh_name])
        push("Remove object and data")
    else:
        edit(bpy.ops.object.delete)


def round_trip(case):
    setup(2)
    before = snapshot()
    if case == 'duplicate':
        duplicate()
        expected = ['Original00', 'Original00.001', 'Original01', 'Original01.001']
    elif case in {'add', 'unrelated'}:
        member('Added')
        push("Add member")
        if case == 'unrelated':
            window().scene = bpy.data.scenes['Observer']
            bpy.data.objects['Anchor'].location.y = 9
            push("Move private object")
            before['Observer']['objects']['Anchor'] = fingerprint_tab(window().scene)['objects']['Anchor']
            window().scene = bpy.data.scenes['Author']
        expected = ['Added', 'Original00', 'Original01']
    else:
        delete_original(case == 'delete_data')
        expected = ['Original01']
    after = snapshot()
    assert invariant(after) == invariant(before)
    assert after['members'] == expected
    assert sorted(after['Author']['objects']) == expected
    assert sorted(after['Observer']['objects']) == sorted(['Anchor', *expected])
    assert after['objects'] == sorted(['Anchor', *expected])
    # Leave an evaluated observer graph and populated caches across removal.
    observer = bpy.data.scenes['Observer']
    with bpy.context.temp_override(scene=observer, view_layer=observer.view_layers[0]):
        bpy.context.evaluated_depsgraph_get().update()
    press('undo')
    verify(before)
    if case in {'add', 'duplicate'}:
        show_observer(before)
        window().scene = bpy.data.scenes['Author']
    press('redo')
    verify(after)
    if case.startswith('delete'):
        show_observer(after)
        window().scene = bpy.data.scenes['Author']
        press('undo')
        verify(before)
        show_observer(before)
    else:
        show_observer(after)


def preparation():
    groups = []
    for index in range(20):
        parent = groups[-1] if index % 4 else window().scene.collection
        group = bpy.data.collections.new(f'Temporary{index}')
        parent.children.link(group)
        groups.append(group)
    sources = list(window().scene.objects)
    for index, obj in enumerate(sources):
        groups[index % len(groups)].objects.link(obj)
    push("Additional collection links")
    with context():
        for _ in range(4):
            for obj in sources:
                obj.hide_viewport = not obj.hide_viewport
            bpy.context.evaluated_depsgraph_get().update()
        for _ in range(2):
            for obj in sources:
                obj.hide_set(not obj.hide_get())
                obj.hide_render = not obj.hide_render
    push("Visibility changes")
    for group in reversed(groups):
        for obj in list(group.objects):
            group.objects.unlink(obj)
    for group in reversed(groups):
        bpy.data.collections.remove(group)
    push("Remove additional links")
    # Deselect is a no-op when every source is already clear.
    with context():
        result = bpy.ops.object.select_all('EXEC_DEFAULT', True, action='DESELECT')
        assert result in ({'FINISHED'}, {'CANCELLED'})
        assert not any(obj.select_get() for obj in window().view_layer.objects)


WALKS = ('churn', 'master_parent', 'parent_material', 'shared_parent', 'two_observers', 'dual_link')


def churn(layout='churn'):
    assert layout in WALKS
    setup(40, layout)
    initial = snapshot()
    assert len(initial['objects']) == 40
    if layout != 'churn':
        assert 'Original00' in initial['Author']['master']
        assert ('Original00' in initial['members']) == (layout == 'dual_link')
    if layout == 'two_observers':
        assert len(initial['members']) == 17 and len(initial['second']) == 20
    preparation()
    active = 'Original01' if layout == 'shared_parent' else 'Original00'
    duplicate(active)
    copies = snapshot()
    edit(bpy.ops.object.parent_set, type='OBJECT', keep_transform=True)
    assert_author()
    parented = snapshot()
    parent = active + '.001'
    for original in initial['objects']:
        copy = original + '.001'
        assert parented['Author']['objects'][copy]['parent'] == (None if copy == parent else parent)
    edit(bpy.ops.object.delete)
    assert_author()
    end = snapshot()

    def inventory(items, doubled):
        return sorted(items + [n + '.001' for n in items]) if doubled else items

    for state in (copies, parented, end):
        doubled = state is not end
        for key in ('members', 'objects', 'second'):
            if key in initial:
                assert state[key] == inventory(initial[key], doubled), key
        for name in ['Author', *observers()]:
            assert sorted(state[name]['objects']) == inventory(sorted(initial[name]['objects']), doubled)
            assert state[name]['master'] == inventory(initial[name]['master'], doubled)
            if name != 'Author':
                assert invariant(state, name) == invariant(initial, name)
    states = [initial] * 4 + [copies, parented, end]
    position = 6
    for delta in [-1] * 6 + [1] * 6 + [-1] * 3 + [1] * 3:
        direction = 'undo' if delta < 0 else 'redo'
        position += delta
        press(direction)
        verify(states[position])
        print("SHARED_PRESS", direction, position, len(bpy.data.objects), flush=True)
    assert len(bpy.data.objects) == 40
    return end


def conflict(case):
    setup(2)
    if case == 'camera':
        obj = bpy.data.objects.new('Added', bpy.data.cameras.new('Lens'))
        shared().objects.link(obj)
    elif case == 'redo':
        delete_original(False)
        press('undo')
        obj = bpy.data.objects['Original00']
    else:
        obj = member('Added')
    if case != 'redo':
        push("Add member")
    b = bpy.data.scenes['Observer']
    private = bpy.data.collections['Private']
    window().scene = b
    push("Observer baseline")
    if case in {'edit', 'undone', 'older_undone', 'older_edit'}:
        obj.location.z = 11
    elif case == 'mesh_edit':
        obj.data.vertices[0].co.z = 3
        obj.data.update()
    elif case == 'mesh_user':
        private.objects.link(bpy.data.objects.new('Second user', obj.data))
    elif case in {'link', 'redo'}:
        private.objects.link(obj)
    elif case == 'master':
        b.collection.objects.link(obj)
    elif case == 'parent':
        bpy.data.objects['Anchor'].parent = obj
    elif case == 'late_parent':
        window().scene = bpy.data.scenes['Author']
        captured = []

        def attach(_scene):
            bpy.data.objects['Anchor'].parent = bpy.data.objects['Added']
            captured.append(snapshot())

        bpy.app.handlers.undo_pre.append(attach)
        try:
            press('undo', 'CANCELLED')
        finally:
            bpy.app.handlers.undo_pre.remove(attach)
        assert captured == [snapshot()]
        show_observer(captured[0])
        return
    elif case == 'camera':
        b.camera = obj
    elif case == 'active':
        b.view_layers['Secondary'].objects.active = obj
    else:
        raise ValueError(case)
    push("Observer change")
    if case in {'undone', 'older_undone'}:
        with context():
            assert bpy.ops.ed.undo() == {'FINISHED'}
        assert bpy.data.objects['Added'].location.z == 0
    window().scene = bpy.data.scenes['Author']
    if case in {'older_edit', 'older_undone'}:
        push("Checkpoint after observer work")
        bpy.data.objects.remove(bpy.data.objects['Added'])
        push("Delete shared member")
        if case == 'older_edit':
            press('undo')
            assert bpy.data.objects['Added'].location.z == 11
    before = snapshot()
    press('redo' if case in {'redo', 'older_edit'} else 'undo', 'CANCELLED')
    assert snapshot() == before
    show_observer(before)


def walk_or_dependency(case):
    if case in WALKS:
        return churn(case)
    from undo_lab_shared_dependencies import dependency
    return dependency(case)


def run(case):
    if case in WALKS or case.startswith('dependency_'):
        expected = walk_or_dependency(case)
        for name in observers():
            show_observer(expected, name)
    elif case in {'duplicate', 'add', 'unrelated', 'delete', 'delete_data'}:
        round_trip(case)
    else:
        conflict(case)
    print('SHARED_OK', case, flush=True)


if __name__ == '__main__':
    run(sys.argv[-1])
