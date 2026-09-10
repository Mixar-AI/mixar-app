# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent post-join native verification; materials are authored by workers."""
import json
from pathlib import Path
import sys
import bpy
from mathutils import Vector

out, *sources = map(Path, sys.argv[sys.argv.index('--')+1:])
out.mkdir(parents=True, exist_ok=False)
snapshots = []
for source in sources:
    receipt = json.loads((source/'result.json').read_text())
    bpy.ops.wm.open_mainfile(filepath=str(source/'parallel-scripts.blend'))
    assert len(bpy.context.scene.objects) == 10 and len(bpy.data.materials) == 11
    shared = bpy.data.materials['SharedMaterial']
    assert shared.roughness == 0.75 and shared.metallic == 0.625
    assert len(set(shared.diffuse_color)) == 1 and shared.diffuse_color[0] in {i/16 for i in range(10)}
    assert shared.users == 11 and shared.use_fake_user # Ten mesh slots plus the fixture's fake user.
    snapshot = []
    for i,row in enumerate(receipt['tasks']):
        obj = bpy.data.objects[row['result']['object']['name']]
        mat = bpy.data.materials['ParallelMaterial'+str(i)]
        assert tuple(obj.location) == (i%5*2, i//5*2, 0)
        assert len(obj.data.vertices) == 8 and len(obj.data.polygons) == 6
        assert len(obj.data.materials) == 2 and obj.data.materials[0] == mat and obj.data.materials[1] == shared
        assert tuple(mat.diffuse_color) == ((i+1)/16, (10-i)/16, 0.25, 1)
        assert mat.roughness == (i+1)/16 and mat.metallic == i/16 and mat.users == 1
        snapshot.append({'location': list(obj.location), 'color': list(mat.diffuse_color),
                         'roughness': mat.roughness, 'metallic': mat.metallic,
                         'vertices': [list(v.co) for v in obj.data.vertices]})
    snapshots.append(snapshot)
    scene = bpy.context.scene
    camera = bpy.data.objects.new('MaterialEvidenceCamera', bpy.data.cameras.new('MaterialEvidenceCamera'))
    scene.collection.objects.link(camera)
    camera.location = (12,-13,15)
    camera.rotation_euler = (Vector((4,1,0))-camera.location).to_track_quat('-Z','Y').to_euler()
    camera.data.type = 'ORTHO'; camera.data.ortho_scale = 13; scene.camera = camera
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x, scene.render.resolution_y = 1200, 800
    scene.render.resolution_percentage = 100
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'MATERIAL'
    scene.display.shading.show_shadows = True
    scene.display.shading.show_cavity = True
    scene.world.color = (.035,.035,.035)
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(out/f'{source.name}.png')
    bpy.ops.render.render(write_still=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out/f'{source.name}-preview.blend'))
assert snapshots[0] == snapshots[1]
(out/'verified.json').write_text(json.dumps({'exact_materials_geometry': True, 'shared_material_slots': 10,
    'snapshots': snapshots, 'render_scope': 'Workbench material display colors, not shader-node authorship'}, indent=2)+'\n')
