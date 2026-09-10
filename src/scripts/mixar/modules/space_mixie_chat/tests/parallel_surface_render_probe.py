# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Render an independently reopened worker-authored scene under normal startup.

Run with --python-exit-code 1 --python THIS_FILE -- FRESH_OUTPUT SOURCE_DIR.
Rendering occurs after all workers have exited. This is saved-surface evidence,
not concurrent viewport or general script-executor validation.
"""

import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector


def main():
    args = sys.argv[sys.argv.index("--") + 1:]
    assert len(args) == 2
    output, source = (Path(arg).resolve() for arg in args)
    output.mkdir(parents=True, exist_ok=False)
    assert sys._is_gil_enabled()
    receipt = json.loads((source / "result.json").read_text())
    assert receipt["gil_enabled"] is False and receipt["exact_topology"]
    assert receipt["distinct_scripts"] == 10
    assert receipt["object_transforms_verified"]
    bpy.ops.wm.open_mainfile(filepath=str(source / "parallel-python-diagnostic.blend"))
    scene = bpy.context.scene
    assert len(scene.objects) == 10
    palette = ((0.12, 0.55, 0.8, 1), (0.85, 0.22, 0.12, 1),
               (0.18, 0.65, 0.35, 1), (0.65, 0.25, 0.8, 1),
               (0.9, 0.6, 0.12, 1), (0.1, 0.72, 0.65, 1),
               (0.8, 0.3, 0.5, 1), (0.35, 0.45, 0.85, 1),
               (0.65, 0.72, 0.18, 1), (0.85, 0.5, 0.28, 1))
    for index in range(10):
        obj = scene.objects[f"ParallelPython{index}"]
        assert len(obj.data.vertices) == 4096 and len(obj.data.polygons) == 3969
        assert not obj.data.validate(verbose=True)
        obj.color = palette[index]
    camera = bpy.data.objects.new("SurfaceEvidenceCamera", bpy.data.cameras.new("SurfaceEvidenceCamera"))
    scene.collection.objects.link(camera)
    camera.location = (7, -9, 13)
    direction = Vector((7, 2.5, 0)) - camera.location
    camera.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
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
    scene.render.filepath = str(output / 'parallel-surfaces.png')
    bpy.context.view_layer.update()
    bpy.ops.render.render(write_still=True)
    assert (output / 'parallel-surfaces.png').stat().st_size > 10000
    bpy.ops.wm.save_as_mainfile(filepath=str(output / 'parallel-surfaces-preview.blend'))
    result = {'source': str(source), 'mesh_objects': 10, 'faces': 39690,
              'distinct_scripts': receipt['distinct_scripts'],
              'source_object_transforms_verified': True,
              'native_mesh_validation_unchanged': True,
              'normal_startup_gil_enabled': sys._is_gil_enabled(),
              'render_after_worker_completion': True}
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print('MIXAR_PARALLEL_SURFACE_RENDER_PASSED', json.dumps(result))


if __name__ == '__main__':
    main()
