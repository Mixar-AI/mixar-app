# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify persisted worker-authored nodes and render their actual shader output."""
import json
from pathlib import Path
import sys
import bpy

out, *sources = map(Path, sys.argv[sys.argv.index('--')+1:])
out.mkdir(parents=True, exist_ok=False)
for source in sources:
    receipt = json.loads((source/'result.json').read_text())
    bpy.ops.wm.open_mainfile(filepath=str(source/'parallel-scripts.blend'))
    assert len(bpy.context.scene.objects) == 10
    for i, row in enumerate(receipt['tasks']):
        obj = bpy.data.objects[row['result']['object']['name']]
        mat = bpy.data.materials['NodeMaterial'+str(i)]
        assert obj.data.materials[0] == mat
        assert tuple(obj.location) == (i%5*2, i//5*2, 0)
        tree = mat.node_tree
        assert len(tree.nodes) == 5 and len(tree.links) == 4
        assert tuple(tree.nodes['Color'].outputs[0].default_value) == ((i+1)/16, (10-i)/16, 0.25, 1)
        assert tree.nodes['Math'].operation == 'MULTIPLY'
        assert tree.nodes['Math'].inputs[1].default_value == 2
        assert tree.nodes['Value'].outputs[0].default_value == 0.5
        assert tree.nodes['Emission'].inputs['Color'].links[0].from_node == tree.nodes['Color']
        assert tree.nodes['Emission'].inputs['Strength'].links[0].from_node == tree.nodes['Math']
    scene = bpy.context.scene
    camera = bpy.data.objects.new('NodeEvidenceCamera', bpy.data.cameras.new('NodeEvidenceCamera'))
    scene.collection.objects.link(camera)
    camera.location = (4, 1, 15)
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = 12
    scene.camera = camera
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 8
    scene.cycles.use_denoising = False
    scene.cycles.seed = 0
    scene.render.resolution_x, scene.render.resolution_y = 480, 240
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(out/f'{source.name}.png')
    bpy.ops.render.render(write_still=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out/f'{source.name}-shader-preview.blend'))
(out/'verified.json').write_text(json.dumps({'workers': 10, 'persisted_shader_graphs': True,
    'render_engine': 'CYCLES CPU', 'scope': 'actual worker-authored emission shader output'}, indent=2))
