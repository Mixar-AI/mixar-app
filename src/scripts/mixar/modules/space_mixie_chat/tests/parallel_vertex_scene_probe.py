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
    faces = [(y*8+x, y*8+x+1, (y+1)*8+x+1, (y+1)*8+x) for y in range(7) for x in range(7)]
    colors = [(0.13, 0.55, 0.8, 1), (0.8, 0.31, 0.15, 1), (0.15, 0.6, 0.3, 1),
              (0.5, 0.22, 0.7, 1), (0.9, 0.65, 0.13, 1)]
    for i in range(11):
        name = f'Target{i}' if i < 10 else 'Shared'
        mesh = bpy.data.meshes.new(name+'Mesh')
        mesh.from_pydata([(x/2, y/2, 0) for y in range(8) for x in range(8)], [], faces)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = (i%5*5, i//5*5, 0)
        mat = bpy.data.materials.new(name+'Material')
        mat.diffuse_color = colors[i%5]
        obj.data.materials.append(mat)
    bpy.ops.wm.save_as_mainfile(filepath=destination)
elif mode == 'partial':
    bpy.ops.wm.open_mainfile(filepath=destination, use_scripts=False)
    meshes = [obj.data for obj in bpy.context.scene.objects if obj.type == 'MESH']
    assert sorted(len(mesh.vertices) for mesh in meshes) == [4, 8]
    cube = next(mesh for mesh in meshes if len(mesh.vertices) == 8)
    assert cube.vertices[0].co.z == 3
    Path(destination).with_name('partial-reopen.json').write_text(
        json.dumps({'objects': 2, 'cube_vertex_z': cube.vertices[0].co.z})+'\n')
    print('VERTEX_PARTIAL_REOPEN_VERIFIED')
else:
    output = Path(destination)
    output.mkdir()
    counts = []
    for source in sources:
        bpy.ops.wm.open_mainfile(filepath=source, use_scripts=False)
        for i in range(10):
            mesh = bpy.data.objects[f'Target{i}'].data
            assert len(mesh.vertices) == 64 and len(mesh.polygons) == 49
            for v in mesh.vertices:
                assert tuple(v.co) == (v.index%8/2, v.index//8/2, v.index%8/16+i/8+0.25)
        common = bpy.data.objects['Shared'].data
        assert tuple(common.vertices[0].co) == (25, 0, 0)
        for v in list(common.vertices)[1:]:
            assert tuple(v.co) == (v.index%8/2, v.index//8/2, 0)
        counts.append({'objects': 11, 'vertices': 704, 'faces': 539, 'shared_x': 25})
    scene = bpy.context.scene
    camera_data = bpy.data.cameras.new('ProofCamera')
    camera = bpy.data.objects.new('ProofCamera', camera_data)
    scene.collection.objects.link(camera)
    camera.location = (13, -23, 32)
    camera.rotation_euler = (Vector((13, 5, 0))-camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera_data.type = 'ORTHO'
    camera_data.ortho_scale = 32
    scene.camera = camera
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'MATERIAL'
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 750
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(output/'vertices.png')
    bpy.ops.render.render(write_still=True)
    (output/'result.json').write_text(json.dumps(counts, indent=2)+'\n')
    print('INDEXED_VERTEX_REOPEN_VERIFIED')
