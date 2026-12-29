# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Render an animated marker camera on a different frame from the viewport."""
from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkout

preview = checkout.load()
from mixar.modules.space_mixie_chat.core import inspection_capture, inspection_preview, render_scene

source = bpy.context.scene
original = source.camera
camera = bpy.data.objects.new("Cut camera", bpy.data.cameras.new("Cut lens"))
source.collection.objects.link(camera)
camera.data.type = 'ORTHO'
for frame, x, scale in [(1, -1, 10), (41, 1, 4)]:
    camera.location = (x, 0, 10)
    camera.keyframe_insert(data_path="location", frame=frame)
    camera.data.ortho_scale = scale
    camera.data.keyframe_insert(data_path="ortho_scale", frame=frame)
source.timeline_markers.new("Opening", frame=1).camera = original
source.timeline_markers.new("Detail", frame=41).camera = camera
source.frame_set(1)
assert source.camera == original and camera.matrix_world.translation.x == -1
scene = render_scene.create(source, inspection=True)
scene.frame_current = 41
rig = inspection_preview.Inspection(source, scene, dict(view='camera', shading='material',
                                                       width=128, height=128), setattr)
try:
    rig.prepare(bpy.context)
    if inspection_capture._native():
        assert scene.camera == camera, "resolve cuts before dispatch"
    scene.cycles.device = 'CPU'
    with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
        assert 'FINISHED' in bpy.ops.render.render(write_still=False)
    assert scene.camera == camera
    result = dict(status='done', render=dict(engine='CYCLES', width=128, height=128),
                  image_url='data:,png')
    rig.finish(result)
    assert result['objects'] == [dict(name='Cube', n=1, x=32, y=64, w=64, h=64)], result
    assert source.camera == original and source.frame_current == 1
finally:
    render_scene.remove_inspection(scene, rig)

print('INSPECTION PASS')
