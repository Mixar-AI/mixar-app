# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Use the real timer driver on an unshown tab. Only the modal invoke needs a GUI."""
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkout
preview = checkout.load()
from mixar.modules.space_mixie_chat.core import inspection_job

win = bpy.context.window_manager.windows[0]
shown = win.scene
source = bpy.data.scenes.new("Agent")
source.view_layers[0].name = "Agent layer"
source.frame_current = 41
source.render.use_single_layer = True
source.render.use_lock_interface = True
obj = bpy.data.objects.new("Subject", bpy.data.objects["Cube"].data)
source.collection.objects.link(obj)
obj.location.z = 5
other = bpy.data.objects.new("Outside focus", obj.data.copy())
source.collection.objects.link(other)
other.location.x = 10
windows = [(w, w.scene, w.scene.frame_current) for w in bpy.context.window_manager.windows]
assert all(scene != source and frame != 41 for w, scene, frame in windows)
initial = set(bpy.data.objects)
calls = []
frames = []


def observe(scene, *_):
    frames.append((scene.name, scene.frame_current))


bpy.app.handlers.render_pre.append(observe)


def invoke(mode, **kwargs):
    scene = bpy.context.scene
    assert mode == 'INVOKE_DEFAULT'
    assert 'scene' not in kwargs and not kwargs['write_still']
    assert scene.get('mixar_internal_render_scene') and scene.frame_current == 41
    assert bpy.context.view_layer.name == 'Agent layer'
    assert scene.frame_subframe == .25
    assert scene.render.use_lock_interface
    assert all(w.scene == tab and tab.frame_current == frame for w, tab, frame in windows)
    calls.append(scene.render.engine)
    if scene.render.engine == 'CYCLES':
        # Background mode can execute the actual render in this exact context,
        # but cannot start an interactive WM job. Simulate its return only.
        scene.cycles.device = 'CPU'
        assert 'FINISHED' in bpy.ops.render.render(**kwargs)
    return {'RUNNING_MODAL'}


preview.bpy = SimpleNamespace(context=bpy.context, app=bpy.app, data=bpy.data,
                              ops=SimpleNamespace(render=SimpleNamespace(render=invoke)))
for budget, engine in [(6, 'CYCLES'), (1, 'BLENDER_WORKBENCH')]:
    key = str(budget).zfill(32)
    args = dict(inspection=dict(view='hero', shading='material', width=128, height=96, focus_objects=['Subject']),
                max_faces=budget)
    source.frame_current = 41
    source.frame_subframe = .25
    with bpy.context.temp_override(scene=source, view_layer=source.view_layers[0]):
        job = inspection_job.begin(bpy.context, key, source, 'session', args, 0, preview._advance)
    source.frame_current = 42
    source.frame_subframe = .5
    preview._job = job
    job['started_at'] -= 10
    job['future'].result(timeout=5)
    assert preview._advance(job) is None
    result = preview.poll(key)
    assert result['status'] == 'running', result
    assert calls[-1] == engine and result['render']['engine'] == engine
    assert preview._job['inspection'].metadata['focus']['objects'][0]['min_z'] == 4
    assert preview._job['inspection'].metadata['focus']['hidden'] == 1
    assert bool(result['render'].get('engine_downgraded')) == (budget == 1)
    if engine == 'CYCLES':
        assert frames == [(preview._job['scene'].name, 41)], frames
        assert preview._job['completed']
        preview._job['inspection'].project()
        preview._job['inspection'].labels.result(timeout=5)
        preview._finish(key, True)
        final = preview.poll(key)
        assert final['status'] == 'done' and final['image_base64'], final.get('error')
    else:
        preview._job['started_at'] -= 3
        assert preview.poll(key)['status'] == 'lost'
    assert source.frame_current == 42 and source.frame_subframe == .5
    assert win.scene == shown and set(bpy.data.objects) == initial
    assert not other.hide_render and other.users == 1
    assert not preview.render_slot.busy()
print('INSPECTION PASS')
