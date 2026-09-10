# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Actual Main bpy entry rejection between asynchronous source-host polls."""
import json
import queue
import time
import threading

import _bpy
import bpy
import bmesh
import gpu
from array import array
from mathutils import Matrix
from mathutils.bvhtree import BVHTree


def run(core, output, saved, names):
    markers = queue.Queue()
    frame_markers = queue.Queue()
    frame_started = threading.Event()
    cached = {}
    original_prepare = core._prepare
    converted = []
    # The native adapter also checks host/batch denial inside this idle frame.
    assert _bpy._mixar_task_frame_call(lambda: 99) == 99

    class Number:
        def __float__(self):
            converted.append(True)
            return 99.0

    def prepare(*args):
        info, records, scene, seconds = original_prepare(*args)
        obj = bpy.data.objects[names[0]]
        mesh = obj.data
        points = mesh.vertices
        bm = bmesh.new()
        vector, matrix = obj.location, obj.matrix_world
        get_points, pointer = points.foreach_get, mesh.as_pointer
        iterator = iter(points)
        buffer = array('f', [0]) * (len(points) * 3)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        image = bpy.data.images.new('MainAccessProbe', width=1, height=1)
        cached.update(obj=obj, mesh=mesh, bm=bm, image=image, points=points,
                      names=[item.name for item in bpy.context.scene.objects])
        cached['actions'] = [
            ('RNA get', lambda: mesh.name),
            ('RNA set', lambda: setattr(mesh, 'name', 'UnclassifiedMainRename')),
            ('bulk coordinates', lambda: get_points('co', buffer)),
            ('native pointer', pointer), ('RNA repr', lambda: repr(mesh)),
            ('RNA hash', lambda: hash(mesh)), ('iterator', lambda: next(iterator, None)),
            ('data lookup', lambda: len(bpy.data.meshes)),
            ('operator call', lambda: _bpy.ops.call('mesh.primitive_cube_add', {})),
            ('operator poll', lambda: _bpy.ops.poll('mesh.primitive_cube_add')),
            ('edit mesh', lambda: bmesh.from_edit_mesh(mesh)),
            ('edit update', lambda: bmesh.update_edit_mesh(mesh)),
            ('BMesh write', lambda: bm.to_mesh(mesh)),
            ('BMesh read', lambda: bm.from_mesh(mesh)),
            ('GPU image', lambda: gpu.texture.from_image(image)),
            ('BMesh invalid arg', lambda: bm.to_mesh(None)),
            ('cached vector get', lambda: vector.x),
            ('cached vector set', lambda: setattr(vector, 'x', 99)),
            ('cached matrix get', lambda: matrix[0][0]),
            ('vector validity', lambda: vector.is_valid),
            ('matrix validity', lambda: matrix.is_valid),
            ('evaluated BMesh', lambda: bm.from_object(obj, depsgraph)),
            ('evaluated BVH', lambda: BVHTree.FromObject(obj, depsgraph)),
            ('conversion callback', lambda: setattr(obj, 'location', (Number(), 0, 0))),
        ]
        for record in records:
            record['builtins']['mark_edit'] = markers.put
            record['builtins']['frame_ready'] = frame_started.is_set
            record['builtins']['mark_frame_seen'] = frame_markers.put
        return info, records, scene, seconds

    # Starting from a conversion callback must not strand its outer RNA frame
    # across a new worker lifetime. Cover both host entry and batch entry under
    # a host that was already acquired by Main.
    obj = bpy.data.objects[names[0]]
    before = tuple(obj.location)
    prepared = core._policy().prepare_batch([{'source': '__result__ = 99'}])
    scene = bpy.context.scene
    attempted = []
    token = None

    class ReentrantNumber:
        def __float__(self):
            try:
                if token is None:
                    opened = _bpy._mixar_task_source_control('open')
                    _bpy._mixar_task_source_control('close', opened)
                else:
                    _bpy._mixar_task_source_control('start', token, prepared, scene, 2)
            except RuntimeError:
                attempted.append('host' if token is None else 'batch')
            else:
                raise AssertionError('Started parallel ownership under a Main RNA frame')
            return before[0]

    obj.location = (ReentrantNumber(), before[1], before[2])
    token = _bpy._mixar_task_source_control('open')
    try:
        obj.location = (ReentrantNumber(), before[1], before[2])
    finally:
        _bpy._mixar_task_source_control('close', token)
    assert attempted == ['host', 'batch'] and tuple(obj.location) == before

    manifest = output/'main-access.json'
    manifest.write_text(json.dumps({'blend_file': str(saved), 'timeout_seconds': 30,
        'scripts': [{'filename': f'main-access-{i}.py', 'objects': {'target': name},
                    'source': (f'target.location.z = 3\nmark_edit({i})\n'
                               'while not frame_ready():\n    value = 1 + 1\n'
                               f'mark_frame_seen({i})\nwhile True:\n    value = 1 + 1')}
                   for i, name in enumerate(names)]}))
    core._prepare = prepare
    try:
        batch = core.SourceBatch(manifest, output/'main-access')
    finally:
        core._prepare = original_prepare

    def rejected():
        for label, action in cached['actions']:
            try:
                action()
            except RuntimeError:
                pass
            else:
                raise AssertionError('Unclassified Main access succeeded: '+label)
        assert not converted
        # Unrelated Python computation and owned local matrices remain usable.
        assert sum(range(100)) == 4950 and Matrix.Identity(4)[0][0] == 1

    try:
        rejected()
        deadline = time.monotonic() + 10
        seen, ticks = set(), 0
        while seen != set(range(10)):
            assert time.monotonic() < deadline
            assert not batch.poll()
            ticks += 1
            # A completed dispatcher callback must never leave its grant active.
            rejected()
            while not markers.empty():
                seen.add(markers.get_nowait())
            time.sleep(0.0005)
        frame_rejections = []

        def frame_action():
            for label, action in [('poll', batch.poll), ('cancel', batch.cancel),
                                  ('finish', batch.finish), ('wait', batch.wait),
                                  ('nested', lambda: _bpy._mixar_task_frame_call(lambda: None))]:
                try:
                    action()
                except RuntimeError as error:
                    assert 'frames' in str(error)
                    frame_rejections.append(label)
                else:
                    raise AssertionError('Reentered source lifecycle from a frame: '+label)
            assert not batch._done
            frame_started.set()
            for name in names:
                bpy.data.objects[name].location.x += 0.25
            bpy.context.view_layer.update()
            # Pure Python workers must progress while Main retains scene access.
            observed = {frame_markers.get(timeout=5) for _ in range(10)}
            assert observed == set(range(10))
            raise KeyError('deliberate frame callback failure')

        try:
            _bpy._mixar_task_frame_call(frame_action)
        except KeyError as error:
            assert error.args == ('deliberate frame callback failure',)
        else:
            raise AssertionError('Frame callback exception was lost')
        rejected()  # Exceptional exit must drop the grant as well as the barrier.
        positions = _bpy._mixar_task_frame_call(
            lambda: sorted(obj.location.x for obj in bpy.context.scene.objects))
        assert positions == [index * 2 + 0.25 for index in range(10)]
        rejected()
        batch.cancel()
        while not batch.poll():
            assert time.monotonic() < deadline
            time.sleep(0.0005)
        rejected()  # Ready is not finalized: batch admission is still held.
        try:
            batch.finish()
        except RuntimeError as error:
            assert 'results and scene were saved' in str(error)
        else:
            raise AssertionError('Cancelled batch reported success')
        obj, mesh = cached['obj'], cached['mesh']
        assert obj.location.z == 3 and mesh.name != 'UnclassifiedMainRename'
        assert tuple(obj.location) == (0.25, 0, 3) and not converted
        assert set(cached['names']) == {item.name for item in bpy.context.scene.objects}
        assert all(item.location.z == 3 for item in bpy.context.scene.objects)
        cached['bm'].from_mesh(mesh)
        assert len(cached['bm'].verts) == 8
        result = {'guarded_main_entries': len(cached['actions']),
                  'reentrant_host_and_batch_start_rejected': attempted,
                  'dispatcher_grant_released_after_each_poll': True,
                  'ready_unfinished_still_rejected': True,
                  'conversion_callback_not_invoked': True,
                  'main_access_recovered_after_finish': True,
                  'frame_lifecycle_rejections': frame_rejections,
                  'python_workers_progressed_inside_frame': 10,
                  'frame_edits_preserved': positions,
                  'frame_exception_released_ownership': True,
                  'idle_frame_admission_rejected': True,
                  'dispatch_edits_preserved': 10, 'poll_ticks': ticks}
        (output/'main-access-proof.json').write_text(json.dumps(result, indent=2)+'\n')
        return result
    finally:
        if not batch._done:
            batch.cancel()
            while not batch.poll():
                time.sleep(0.0005)
            try:
                batch.finish()
            except RuntimeError:
                pass
        cached['bm'].free()
