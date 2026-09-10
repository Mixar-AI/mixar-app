# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixed operator batch persistence/render proof: -- OUTPUT create|reopen [SOURCE]."""
import hashlib
import json
from array import array
from pathlib import Path
import sys

import bpy
import _bpy
from mathutils import Vector


def fingerprint(obj):
    mesh = obj.data
    values = array('f', [0]) * (len(mesh.vertices) * 3)
    mesh.vertices.foreach_get('co', values)
    assert not mesh.validate(verbose=False)
    return {'name': obj.name, 'coordinates_sha256': hashlib.sha256(values.tobytes()).hexdigest(),
            'vertices': len(mesh.vertices), 'faces': [list(p.vertices) for p in mesh.polygons],
            'location': list(obj.location), 'rotation': list(obj.rotation_euler),
            'scale': list(obj.scale), 'uv_layers': len(mesh.uv_layers)}


def render(output, objects):
    colors = ((0.12, 0.55, 0.8, 1), (0.85, 0.22, 0.12, 1),
              (0.18, 0.65, 0.35, 1), (0.65, 0.25, 0.8, 1),
              (0.9, 0.6, 0.12, 1), (0.1, 0.72, 0.65, 1),
              (0.8, 0.3, 0.5, 1), (0.35, 0.45, 0.85, 1),
              (0.65, 0.72, 0.18, 1), (0.85, 0.5, 0.28, 1))
    for obj, color in zip(objects, colors):
        obj.color = color
    scene = bpy.context.scene
    camera = bpy.data.objects.new('OperatorEvidenceCamera', bpy.data.cameras.new('OperatorEvidenceCamera'))
    scene.collection.objects.link(camera)
    camera.location = (6.5, -12, 16)
    camera.rotation_euler = (Vector((6.5, 1.5, 0.5)) - camera.location).to_track_quat('-Z', 'Y').to_euler()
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
    scene.render.filepath = str(output / 'operator-primitives.png')
    bpy.context.view_layer.update()
    bpy.ops.render.render(write_still=True)
    assert (output / 'operator-primitives.png').stat().st_size > 10000
    bpy.ops.wm.save_as_mainfile(filepath=str(output / 'operator-primitives-preview.blend'))


def main():
    args = sys.argv[sys.argv.index('--') + 1:]
    output, mode = Path(args[0]).resolve(), args[1]
    output.mkdir(parents=True, exist_ok=False)
    assert sys._is_gil_enabled()
    if mode == 'create':
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        active, selection = bpy.context.active_object, tuple(bpy.context.selected_objects)
        batch = _bpy._mixar_task_operator_probe(bpy.context.scene)
        assert bpy.context.active_object is active
        assert tuple(bpy.context.selected_objects) == selection
        objects = []
        for index, row in enumerate(batch['tasks']):
            if row['error'] is not None:
                raise row['error']
            assert row['publication_error'] is None
            obj, mesh, view = row['result']
            assert row['created_ids'] == (mesh, obj)
            assert not view.is_valid and obj.data is mesh
            assert obj.name in bpy.context.scene.objects
            assert len(mesh.vertices) == (8 if index % 2 == 0 else 4)
            assert len(mesh.polygons) == (6 if index % 2 == 0 else 1)
            assert tuple(obj.location) == (index % 5 * 3, index // 5 * 3, index * 0.125)
            objects.append(obj)
        assert len(bpy.context.scene.objects) == 10
        receipt = {'scope': 'fixed_operator_programs_not_public_parallel_bpy',
                   'gil_enabled': sys._is_gil_enabled(), 'main_selection_preserved': True,
                   'created_ids': sum(len(row['created_ids']) for row in batch['tasks']),
                   'objects': [fingerprint(obj) for obj in objects],
                   'main_dispatch_executed': batch['main_dispatch_executed'],
                   'native_threads': [row['native_thread_id'] for row in batch['tasks']]}
        assert len(set(receipt['native_threads'])) == 10
        bpy.ops.wm.save_as_mainfile(filepath=str(output / 'operator-primitives.blend'))
    else:
        assert mode == 'reopen'
        source = Path(args[2]).resolve()
        saved = json.loads((source / 'result.json').read_text())
        bpy.ops.wm.open_mainfile(filepath=str(source / 'operator-primitives.blend'))
        objects = [bpy.data.objects[item['name']] for item in saved['objects']]
        assert [fingerprint(obj) for obj in objects] == saved['objects']
        assert len(bpy.context.scene.objects) == 10
        render(output, objects)
        receipt = {'source': str(source), 'independent_reopen': True, 'objects': 10,
                   'cubes': 5, 'planes': 5, 'faces': 35, 'exact_geometry_and_transforms': True,
                   'native_validation_unchanged': True, 'render_after_worker_completion': True}
    (output / 'result.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print('MIXAR_PARALLEL_OPERATORS_PASSED', json.dumps(receipt))


if __name__ == '__main__':
    main()
