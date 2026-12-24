# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Background worker. Always open the same saved input for a measured operation."""
import json
import os
from pathlib import Path
import sys
import time
import traceback

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extended  # noqa: E402
from saved import explain, fingerprint  # noqa: E402

C, D, ops = bpy.context, bpy.data, bpy.ops


def save(path):
    opts = {}
    if 'file_extension' in ops.wm.save_as_mainfile.get_rna_type().properties:
        opts['file_extension'] = 'BLEND'
    result = ops.wm.save_as_mainfile(filepath=str(path), compress=False, check_existing=False,
                                   relative_remap=False, **opts)
    assert result == {'FINISHED'} and path.stat().st_size


def create(root, n, filler, linked):
    ops.wm.read_factory_settings(use_empty=True)
    first = C.scene.collection
    second = D.scenes.new('Other').collection

    def group(name, parent):
        collection = D.collections.new(name)
        parent.children.link(collection)
        return collection

    group_a = group('A', first)
    group_b = group('B', first)
    nested = group('Nested', group_a)
    group_b.children.link(nested)
    second.children.link(nested)
    mat = D.materials.new('Surface')
    mat.use_nodes = True
    mesh = D.meshes.new('Panel')
    mesh.from_pydata([(0, 0, 0), (0, 1, 0), (1, 0, 0)], [], [(0, 1, 2)])
    mesh.materials.append(mat)
    mesh.update()

    def add(name, parent, data=None):
        ob = D.objects.new(name, data)
        parent.objects.link(ob)
        return ob

    anchor = add('Parent', first)
    targets = []
    for i in range(n):
        ob = add('Piece' if i != 1 else 'Piece.004', group_a, mesh.copy())
        ob['target'] = i + 1
        ob.location = (i, i % 5, i % 2)
        ob.parent = targets[0] if i in (1, 2) else anchor
        targets.append(ob)
    group_b.objects.link(targets[0])
    second.objects.link(targets[1])
    nested.objects.link(targets[2])
    targets[-1].data.materials.append(D.materials.new('Second'))
    # Nested collection instances exercise indirect instantiation on paste.
    outer = D.collections.new('Outer')
    inner = D.collections.new('Inner')
    add('Inner member', inner, mesh)
    instance = add('Nested instance', outer)
    instance.instance_type, instance.instance_collection = 'COLLECTION', inner
    for i in range(2):
        instance = add('Instance', first)
        instance.instance_type, instance.instance_collection = 'COLLECTION', outer
        instance['instancer'] = True
    add('Other user', second, targets[1].data)
    child = add('Child', first, mesh)
    child.parent = targets[4]
    child.modifiers.new('Mirror', 'MIRROR').mirror_object = targets[4]
    child.constraints.new('COPY_LOCATION').target = targets[5]
    curve = child.driver_add('scale', 0)
    var = curve.driver.variables.new()
    var.type = 'TRANSFORMS'
    var.targets[0].id = targets[5]
    curve.driver.expression = var.name
    for i in range(filler):
        add(f'Filler{i:06}', group_b, mesh)
    extended.write_groups(D, root, targets)
    # Separate source so link and append both exercise fresh IDs and name collisions.
    for ob in targets:
        ob.asset_mark()
    D.libraries.write(str(root / 'assets.blend'), set(targets))
    (root / 'assets.json').write_text(json.dumps([{'name': o.name} for o in targets]), encoding='utf8')
    for ob in targets:
        ob.asset_clear()
    targets[3].use_fake_user = True
    if linked:
        D.libraries.write(str(root / 'library.blend'), {child})
        with D.libraries.load(str(root / 'library.blend'), link=True) as (_, dest):
            dest.objects = ['Child', targets[4].name]
        for ob in dest.objects:
            group_b.objects.link(ob)
    C.view_layer.update()
    save(root / 'start.blend')


def key(item):
    return [item.name, item.library.filepath if item.library else ''] if item else None


def snapshot():
    # Capture live orphan counts too. Saving may drop zero-user IDs.
    counts = {}
    for prop in D.bl_rna.properties:
        if prop.type == 'COLLECTION':
            counts[prop.identifier] = [[key(item), item.users] for item in getattr(D, prop.identifier)]
    layers = []
    for scene in D.scenes:
        for layer in scene.view_layers:
            layers.append([key(scene), layer.name, key(layer.objects.active),
                           [key(ob) for ob in layer.objects if ob.select_get(view_layer=layer)]])
    return dict(scene=key(C.scene), ids=counts, layers=layers, parents=[[key(o), key(o.parent)] for o in D.objects],
                groups=[[key(c), [key(o) for o in c.objects]] for c in D.collections])


def transform_state(case):
    """Capture original transforms and drawing coordinates outside the timed interval."""
    def matrix(m):
        return [[float(v).hex() for v in row] for row in m]

    state = {}
    for ob in C.view_layer.objects:
        if case.startswith('join_pencil') and ob.type == 'GREASEPENCIL':
            for layer in ob.data.layers:
                for frame in layer.frames:
                    for i, stroke in enumerate(frame.drawing.strokes):
                        state[f'{ob.name_full}/{layer.name}/{frame.frame_number}/stroke{i}'] = [
                            [float(v).hex() for v in pt.position] for pt in stroke.points]
        elif not ob.get('target') and ob.name != 'Child' and ob != C.active_object:
            continue
        state[ob.name_full] = dict(world=matrix(ob.matrix_world), inverse=matrix(ob.matrix_parent_inverse),
                                   vertices=list(ob.parent_vertices), scale=list(ob.scale))
    return state


def edit_mode():
    assert ops.object.mode_set(mode='EDIT') == {'FINISHED'}
    return ops.object.mode_set(mode='OBJECT')


def operate(root, case, n, timing):
    ops.object.select_all(action='DESELECT')
    if timing:
        targets = []
        for ob in C.view_layer.objects:
            if (ob.type == 'MESH' and not ob.library and not ob.hide_select and not ob.modifiers
                    and ob.visible_get() and (case != 'parent_clear' or ob.parent)):
                targets.append(ob)
                if len(targets) == n:
                    break
    else:
        targets = sorted((o for o in C.view_layer.objects if not o.library and o.get('target')),
                         key=lambda o: o['target'])
    assert len(targets) == n, (case, len(targets), n)
    if case == 'paste_instances':
        targets += [o for o in C.view_layer.objects if o.get('instancer')]
        assert len(targets) == n + 2
    if case == 'linked_delete':
        targets = [o for o in C.view_layer.objects if o.library and o.get('target')]
        assert targets
    for ob in targets:
        ob.select_set(True)
    C.view_layer.objects.active = targets[-1]
    C.view_layer.update()
    assert len(C.selected_objects) == len(targets)
    if case in ('paste', 'paste_instances'):
        temp = root / 'clipboard'
        temp.mkdir(exist_ok=True)
        C.preferences.filepaths.temporary_directory = str(temp) + os.sep
        assert Path(bpy.app.tempdir).resolve().is_relative_to(temp.resolve())
        assert ops.view3d.copybuffer() == {'FINISHED'}
    directory = str(root / 'assets.blend' / 'Object') + os.sep
    files = [{'name': o.name} for o in targets]
    signature = [[key(o), key(o.data)] for o in targets]
    if timing and case in ('append', 'link'):
        files = json.loads((root / 'assets.json').read_text(encoding='utf8'))

    def load(operator):
        return operator(directory=directory, filename=files[0]['name'], files=files)

    scene_before, count_before = len(C.scene.objects), len(D.objects)
    actions = {
        'duplicate': ops.object.duplicate,
        'move': lambda: ops.object.move_to_collection(
            collection_uid=C.scene.collection.children[-1].session_uid),
        'delete': ops.object.delete, 'linked_delete': ops.object.delete,
        'global': lambda: ops.object.delete(use_global=True),
        'join': ops.object.join, 'paste': ops.view3d.pastebuffer,
        'paste_instances': ops.view3d.pastebuffer, 'edit_mode': edit_mode,
        'link_material': lambda: ops.object.make_links_data(type='MATERIAL'),
        'link_groups': lambda: ops.object.make_links_data(type='GROUPS'),
        'parent_clear': lambda: ops.object.parent_clear(type='CLEAR_KEEP_TRANSFORM'),
        'parent_set': lambda: ops.object.parent_set(type='OBJECT', keep_transform=True),
        'single': lambda: ops.object.make_single_user(object=True, obdata=True),
        'remove_all': ops.collection.objects_remove_all,
        'link_data': lambda: ops.object.make_links_data(type='OBDATA'),
        'append': lambda: load(ops.wm.append),
        'link': lambda: load(ops.wm.link),
        'linked_scene': lambda: ops.scene.new(type='LINK_COPY'),
        'full_scene': lambda: ops.scene.new(type='FULL_COPY'),
        'instance': lambda: ops.object.collection_instance_add(collection=C.scene.collection.children[0].name),
        'batch_remove': lambda: D.batch_remove(ids=targets),
        'remove': lambda: [D.objects.remove(o, do_unlink=True) for o in targets],
    }
    verify = None
    if case in extended.CASES + extended.LINKED:
        actions[case], ready, verify = extended.prepare(bpy, root, case, targets)
        if case in extended.WINDOWED:
            for _ in range(120):
                yield .1
                if ready():
                    break
            else:
                raise AssertionError(f'Outliner selection mismatch (missing, extra) {ready.delta}')
    trace = not timing and (case in extended.PARENTS or case.startswith('join_pencil'))
    before = transform_state(case) if trace else None
    print('BEGIN OPERATOR', flush=True)
    start = time.perf_counter()
    status = actions[case]()
    end = time.perf_counter()
    C.view_layer.update()
    updated = time.perf_counter()
    print('END OPERATOR', flush=True)
    if verify:
        verify()
    if case == 'override_cancel':
        assert status == {'CANCELLED'}, (case, status)
    elif case not in ('remove', 'batch_remove', 'linked_delete'):
        assert status == {'FINISHED'}, (case, status)
    if case in ('paste', 'paste_instances', 'append', 'link', 'duplicate'):
        assert len(D.objects) >= count_before + len(targets), (case, count_before, len(D.objects))
    if case in ('delete', 'global', 'remove', 'batch_remove'):
        assert len(C.scene.objects) < scene_before
    if case == 'join':
        assert len(C.scene.objects) < scene_before and C.active_object
    if case == 'parent_clear':
        assert all(o.parent is None for o in targets)
    result = dict(ms=1000*(end-start), update_ms=1000*(updated-end),
                  status=sorted(status) if isinstance(status, set) else None, targets=signature)
    if timing:
        result.update(objects=len(D.objects), selected=len(C.selected_objects), active=key(C.active_object))
        return result
    if trace:
        result['before'] = before
        result['after'] = transform_state(case)
    result['live'] = snapshot()
    save(root / 'result.blend')
    return result


def main():
    if not __debug__:
        raise RuntimeError("Differential checks require assertions")
    action, path, case, n, filler, linked = sys.argv[sys.argv.index('--') + 1:]
    root = Path(path)
    assert sys.large_scene_mode == os.environ['LARGE_SCENE_MODE']
    C.preferences.filepaths.save_version = 0
    if action == 'create':
        create(root, int(n), int(filler), int(linked))
        return
    if action == 'read':
        result = dict(reopened=snapshot())
        # A common stock writer strips build-specific DNA and uses the same path.
        save(root / 'canonical.blend')
        canonical = root / 'canonical.blend'
        windowed = case in extended.WINDOWED
        blocks = result['blocks'] = fingerprint(canonical, windowed)
        reference = root / f'{case}-stock' / 'canonical.blend'
        if reference.exists():
            state = root / f'{case}-stock-read' / 'state.json'
            expected = json.loads(state.read_text(encoding='utf8'))['blocks']
            if blocks != expected:
                index = next((i for i, pair in enumerate(zip(expected, blocks)) if pair[0] != pair[1]),
                             min(len(expected), len(blocks)))
                result['block_difference'] = explain(reference, canonical, index, windowed)
    else:
        operation = operate(root, case, int(n), action == 'timing')

        def advance():
            try:
                return next(operation)
            except StopIteration as stop:
                Path('state.json').write_text(json.dumps(stop.value, allow_nan=False), encoding='utf8')
                if not bpy.app.background:
                    ops.wm.quit_blender()
                return None

        if bpy.app.background:
            assert case not in extended.WINDOWED
            assert advance() is None
        else:
            def tick():
                try:
                    return advance()
                except Exception:
                    traceback.print_exc()
                    sys.stderr.flush()
                    os._exit(2)

            bpy.app.use_userpref_skip_save_on_exit = True
            C.preferences.view.show_splash = False
            C.preferences.view.use_save_prompt = False
            C.preferences.filepaths.use_auto_save_temporary_files = False
            bpy.app.timers.register(tick, first_interval=.25)
        return
    Path('state.json').write_text(json.dumps(result, allow_nan=False), encoding='utf8')


if __name__ == '__main__':
    main()
