# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixed creation batch, independent reopening and post-join render proof.

-- OUTPUT create
-- OUTPUT reopen SOURCE_OUTPUT
Normal startup keeps the GIL. The same native fixture also runs inside both
isolated GIL profiles; this is not public arbitrary-source or GUI concurrency.
"""
import json
import math
from array import array
from pathlib import Path
import sys

import bpy
import _bpy
from mathutils import Vector


def expected_coordinates():
    f32 = lambda value: array('f', [value])[0]
    result = array('f')
    for y in range(32):
        for x in range(32):
            px = f32(x / 31 * 2)
            for _ in range(20):
                px = f32(px + 0.125)
            result.extend((px, y / 31 * 2,
                           math.sin(x / 31 * math.pi) * math.sin(y / 31 * math.pi) * 0.5))
    return result


def verify(objects):
    expected = expected_coordinates()
    assert len(objects) == 10
    for index, obj in enumerate(objects):
        assert obj.name in bpy.context.scene.objects
        assert tuple(obj.location) == (index % 5 * 3, index // 5 * 3, index * 0.125)
        mesh = obj.data
        assert len(mesh.vertices) == 1024 and len(mesh.polygons) == 961
        values = array('f', [0]) * 3072
        mesh.vertices.foreach_get('co', values)
        assert values == expected, index
        assert not mesh.validate(verbose=False)


def render(output, objects):
    colors = ((0.12, 0.55, 0.8, 1), (0.85, 0.22, 0.12, 1),
              (0.18, 0.65, 0.35, 1), (0.65, 0.25, 0.8, 1),
              (0.9, 0.6, 0.12, 1), (0.1, 0.72, 0.65, 1),
              (0.8, 0.3, 0.5, 1), (0.35, 0.45, 0.85, 1),
              (0.65, 0.72, 0.18, 1), (0.85, 0.5, 0.28, 1))
    for obj, color in zip(objects, colors):
        obj.color = color
    scene = bpy.context.scene
    camera = bpy.data.objects.new('CreationEvidenceCamera', bpy.data.cameras.new('CreationEvidenceCamera'))
    scene.collection.objects.link(camera)
    camera.location = (9.5, -10, 16)
    camera.rotation_euler = (Vector((9.5, 2.5, 0.5)) - camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = 17
    scene.camera = camera
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x = 1440
    scene.render.resolution_y = 810
    scene.render.resolution_percentage = 100
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'OBJECT'
    scene.display.shading.show_shadows = True
    scene.display.shading.show_cavity = True
    scene.display.shading.cavity_type = 'BOTH'
    scene.display.shading.background_type = 'WORLD'
    scene.world.color = (0.035, 0.035, 0.035)
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(output / 'created-surfaces.png')
    bpy.context.view_layer.update()
    bpy.ops.render.render(write_still=True)
    assert (output / 'created-surfaces.png').stat().st_size > 10000
    bpy.ops.wm.save_as_mainfile(filepath=str(output / 'created-surfaces-preview.blend'))


def main():
    args = sys.argv[sys.argv.index('--') + 1:]
    output = Path(args[0]).resolve()
    mode = args[1]
    output.mkdir(parents=True, exist_ok=False)
    assert sys._is_gil_enabled()
    if mode == 'create':
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        batch = _bpy._mixar_task_creation_probe(bpy.context.scene)
        objects = []
        for row in batch['tasks']:
            if row['error'] is not None:
                raise row['error']
            obj, mesh, view, checksum, cpu = row['result']
            assert row['created_ids'] == (mesh, obj)
            assert row['publication_error'] is None
            changes = {item['id']: item for item in row['affected_ids']}
            assert set(changes) == {mesh, obj, bpy.context.scene}
            assert changes[mesh] == {'id': mesh, 'geometry': True, 'transform': False, 'relations': False, 'shading': False}
            assert changes[obj] == {'id': obj, 'geometry': False, 'transform': True, 'relations': False, 'shading': False}
            assert changes[bpy.context.scene] == {'id': bpy.context.scene, 'geometry': False, 'transform': False, 'relations': True, 'shading': False}
            assert not view.is_valid
            assert checksum == sum(i*i for i in range(100000))
            objects.append(obj)
        verify(objects)
        receipt = {'scope': 'fixed_creation_programs_not_public_parallel_bpy',
                   'gil_enabled': sys._is_gil_enabled(),
                   'created_ids': sum(len(row['created_ids']) for row in batch['tasks']),
                   'objects': [obj.name for obj in objects], 'faces': 9610,
                   'native_threads': [row['native_thread_id'] for row in batch['tasks']],
                   'main_dispatch_executed': batch['main_dispatch_executed'],
                   'exact_geometry': True, 'native_validation_unchanged': True,
                   'affected_kinds_verified': True}
        assert len(set(receipt['native_threads'])) == 10
        bpy.ops.wm.save_as_mainfile(filepath=str(output / 'created-surfaces.blend'))
    else:
        assert mode == 'reopen'
        source = Path(args[2]).resolve()
        original = json.loads((source / 'result.json').read_text())
        bpy.ops.wm.open_mainfile(filepath=str(source / 'created-surfaces.blend'))
        objects = [bpy.data.objects[name] for name in original['objects']]
        verify(objects)
        assert len(bpy.context.scene.objects) == 10
        render(output, objects)
        receipt = {'source': str(source), 'independent_reopen': True, 'objects': 10,
                   'faces': 9610, 'exact_geometry': True, 'native_validation_unchanged': True,
                   'render_after_worker_completion': True}
    (output / 'result.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print('MIXAR_PARALLEL_CREATION_PASSED', json.dumps(receipt))


if __name__ == '__main__':
    main()
