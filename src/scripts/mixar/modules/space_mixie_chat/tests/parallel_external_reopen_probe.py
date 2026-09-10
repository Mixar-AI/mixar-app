# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent native geometry verification and render after external batches."""
from array import array
import json
from pathlib import Path
import sys

import bpy
import _bpy
from mathutils import Vector

output, *sources = map(Path, sys.argv[sys.argv.index('--') + 1:])
output.mkdir(parents=True, exist_ok=False)
assert sys._is_gil_enabled()
try:
    _bpy._mixar_task_sources_run([], bpy.context.scene, 1)
except RuntimeError:
    pass
else:
    raise AssertionError('External bridge admitted normal startup')
verified = []
for source in sources:
    data = json.loads((source/'result.json').read_text())
    bpy.ops.wm.open_mainfile(filepath=str(source/'parallel-scripts.blend'))
    objects = []
    for index, row in enumerate(data['tasks']):
        obj = bpy.data.objects[row['result']['object']['name']]
        objects.append(obj)
        mesh = obj.data
        assert tuple(obj.location) == (index%5*6, index//5*6, index/8)
        assert tuple(obj.rotation_euler) == (0, 0, 0) and tuple(obj.scale) == (1, 1, 1)
        values = array('f', [0]) * (len(mesh.vertices)*3)
        mesh.vertices.foreach_get('co', values)
        if index % 2 == 0:
            expected = array('f', (v for y in range(32) for x in range(32) for v in (x/8+12.5, y/8, 0)))
            faces = [(y*32+x, y*32+x+1, (y+1)*32+x+1, (y+1)*32+x)
                     for y in range(31) for x in range(31)]
            assert values == expected
            assert [tuple(face.vertices) for face in mesh.polygons] == faces
        else:
            assert len(mesh.vertices) == 8 and len(mesh.polygons) == 6
            assert {tuple(values[i:i+3]) for i in range(0, len(values), 3)} == {
                (x+12.5, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)}
        assert not mesh.validate(verbose=False)
    assert len(bpy.context.scene.objects) == 10
    verified.append({'source': str(source), 'exact_coordinates': True, 'objects': 10,
                     'faces': sum(len(obj.data.polygons) for obj in objects)})
# Render the final, GIL-off batch after the independent native checks.
colors = ((0.12, .55, .8, 1), (.85, .22, .12, 1), (.18, .65, .35, 1), (.65, .25, .8, 1),
          (.9, .6, .12, 1), (.1, .72, .65, 1), (.8, .3, .5, 1), (.35, .45, .85, 1),
          (.65, .72, .18, 1), (.85, .5, .28, 1))
for obj, color in zip(objects, colors):
    obj.color = color
scene = bpy.context.scene
camera = bpy.data.objects.new('ExternalEvidenceCamera', bpy.data.cameras.new('ExternalEvidenceCamera'))
scene.collection.objects.link(camera)
camera.location = (25, -22, 30)
camera.rotation_euler = (Vector((25, 4, 0.5))-camera.location).to_track_quat('-Z', 'Y').to_euler()
camera.data.type = 'ORTHO'
camera.data.ortho_scale = 35
scene.camera = camera
scene.render.engine = 'BLENDER_WORKBENCH'
scene.render.resolution_x, scene.render.resolution_y = 1440, 810
scene.render.resolution_percentage = 100
scene.display.shading.light = 'STUDIO'
scene.display.shading.color_type = 'OBJECT'
scene.display.shading.show_shadows = True
scene.display.shading.show_cavity = True
scene.display.shading.cavity_type = 'BOTH'
scene.display.shading.background_type = 'WORLD'
scene.world.color = (.035, .035, .035)
scene.render.image_settings.file_format = 'PNG'
scene.render.filepath = str(output/'external-scripts.png')
bpy.ops.render.render(write_still=True)
assert (output/'external-scripts.png').stat().st_size > 10000
bpy.ops.wm.save_as_mainfile(filepath=str(output/'external-scripts-preview.blend'))
(output/'result.json').write_text(json.dumps({'verified': verified, 'render_after_join': True}, indent=2)+'\n')
print('MIXAR_EXTERNAL_REOPEN_PASSED')
