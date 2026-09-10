# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
import json
from pathlib import Path
import sys
import bpy
from mathutils import Vector

mode, destination, *sources = sys.argv[sys.argv.index('--')+1:]
if mode == 'fixture':
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    mesh = bpy.data.meshes.new('TemplateMesh')
    mesh.from_pydata([(x/8, y/8, 0) for y in range(16) for x in range(16)], [],
                    [(y*16+x, y*16+x+1, (y+1)*16+x+1, (y+1)*16+x)
                     for y in range(15) for x in range(15)])
    mat = bpy.data.materials.new('CopyMaterial')
    mat.diffuse_color = (0.12, 0.6, 0.8, 1)
    mesh.materials.append(mat)
    obj = bpy.data.objects.new('Template', mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.wm.save_as_mainfile(filepath=destination)
elif mode == 'partial':
    bpy.ops.wm.open_mainfile(filepath=destination, use_scripts=False)
    assert len(bpy.context.scene.objects) == 3 and len(bpy.data.meshes) == 2
    unique = bpy.data.objects['UniquePartial']
    assert unique.data.vertices[0].co.z == 9
    others = [obj for obj in bpy.context.scene.objects if obj != unique]
    assert others[0].data is others[1].data and others[0].data is not unique.data
    assert others[0].data.vertices[0].co.z == -1
    assert sorted(obj.location.x for obj in others) == [0, 4]
    Path(destination).with_name('partial-reopen.json').write_text(json.dumps({'objects': 3, 'meshes': 2, 'copied_vertex_z': 9})+'\n')
else:
    output = Path(destination)
    output.mkdir()
    checks = []
    for source in sources:
        source = Path(source)
        receipt = json.loads((source/'result.json').read_text())
        bpy.ops.wm.open_mainfile(filepath=str(source/'parallel-scripts.blend'), use_scripts=False)
        template = bpy.data.objects['Template']
        shared = template.data
        assert bpy.context.active_object is template
        assert set(bpy.context.selected_objects) == {template}
        assert len(bpy.context.scene.objects) == 21 and len(bpy.data.meshes) == 11
        assert shared.users == 11
        for v in shared.vertices:
            assert tuple(v.co) == (v.index%16/8+25, v.index//16/8, 0)
        material = shared.materials[0]
        for i, row in enumerate(receipt['tasks']):
            linked = bpy.data.objects[row['result']['linked']]
            unique = bpy.data.objects[row['result']['unique']]
            assert linked.data is shared and unique.data is not shared and unique.data.users == 1
            assert unique.data.materials[0] is material
            assert tuple(linked.location) == (i%5*3-25, i//5*3, 0)
            assert tuple(unique.location) == (i%5*3, (i//5+2)*3, 0)
            assert len(unique.data.vertices) == 256 and len(unique.data.polygons) == 225
            for v in unique.data.vertices:
                x, y = v.index%16, v.index//16
                assert tuple(v.co) == (x/8, y/8, x*(15-x)*y*(15-y)/4096+i/8)
        checks.append({'objects': 21, 'meshes': 11, 'shared_users': 11, 'independent_coordinates_verified': 2560})
    # Present the twenty copies; the unchanged template remains in the saved source scene.
    template.hide_render = True
    scene = bpy.context.scene
    camera_data = bpy.data.cameras.new('ProofCamera')
    camera = bpy.data.objects.new('ProofCamera', camera_data)
    scene.collection.objects.link(camera)
    camera.location = (8, -15, 24)
    camera.rotation_euler = (Vector((7, 5, 0))-camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera_data.type = 'ORTHO'
    camera_data.ortho_scale = 19
    scene.camera = camera
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'MATERIAL'
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(output/'copies.png')
    bpy.ops.render.render(write_still=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(output/'copy-preview.blend'))
    (output/'result.json').write_text(json.dumps(checks, indent=2)+'\n')
    print('COPY_REOPEN_VERIFIED')
