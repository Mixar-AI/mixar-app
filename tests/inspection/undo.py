# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Real undo stacks and private inspection IDs, without a GUI render thread."""
import os
from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkout
preview = checkout.load()
from mixar.modules.space_mixie_chat.core import inspection_job, render_scene

wm = bpy.context.window_manager
per_tab = os.environ['MIXAR_PER_TAB_UNDO'] == '1'
wm.mixar_per_tab_undo = per_tab
preview._install()
other = bpy.data.scenes.new("Other tab")
for scene, name in ((bpy.context.scene, "_rv_cam"), (other, "_rv_sun")):
    obj = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene.collection.objects.link(obj)
other.world = bpy.data.worlds.new('_rv_world')


def inventory():
    return {kind: sorted((item.name, item.session_uid) for item in getattr(bpy.data, kind))
            for kind in ('scenes', 'collections', 'objects', 'meshes', 'lights', 'cameras', 'worlds')}


def push(value):
    bpy.data.objects['Cube'].location.x = value
    with bpy.context.temp_override(window=wm.windows[0]):
        assert 'FINISHED' in bpy.ops.ed.undo_push(message=f'Move to {value}')


def walk(op, value):
    with bpy.context.temp_override(window=wm.windows[0]):
        assert 'FINISHED' in getattr(bpy.ops.ed, op)(), op
    assert bpy.data.objects['Cube'].location.x == value
    assert inventory() == baseline, (op, inventory(), baseline)
    assert bpy.data.objects['_rv_cam'] in bpy.context.scene.objects[:]
    assert bpy.data.scenes['Other tab'].world.name == '_rv_world'
    assert not preview.render_slot.busy() and preview._job is None


def prepare(key):
    context = bpy.context
    job = inspection_job.begin(context, key, context.scene, '', {'inspection': {'view': 'hero'}},
                               0, preview._advance)
    preview._job = job
    return job


def rendering(key):
    # Stop at the boundary immediately before invoke. Background mode has
    # no modal WM job. Undo pre runs after WM_jobs_kill_all in the editor.
    source = bpy.context.scene
    scene = render_scene.create(source, inspection=True)
    token = preview.render_slot.acquire('agent-preview:' + key)
    assert token
    job = dict(key=key, scene=scene, render_scene=scene, reservation=token, settings=[],
               revision=0, scene_session='', started_at=0, finishing=False)
    preview._job = job
    job['render'] = preview._configure(bpy.context, source, scene, setattr, job,
                                       inspection=dict(view='hero', shading='material',
                                                       width=128, height=96), use_gpu=False)
    assert len(job['inspection'].created) == 5
    preview.render_slot.phase(token, 'rendering')


push(0)
baseline = inventory()
push(1)
for op, value in [('undo', 0), ('redo', 1)]:
    key = 'prepare-' + op
    job = prepare(key)
    walk(op, value)
    assert preview.poll(key)['status'] == 'cancelled'
    assert preview._advance(job) is None

rendering('finish')
push(2)
assert 'FINISHED' in bpy.ops.render.render(scene=preview._job['scene'].name, write_still=False)
preview._finish('finish', True)
assert preview.poll('finish')['status'] == 'done'
assert inventory() == baseline
walk('undo', 1)
walk('redo', 2)
for op, value in [('undo', 1), ('redo', 2)]:
    key = 'render-' + op
    rendering(key)
    preview._schedule(False)
    walk(op, value)
    assert preview.poll(key)['status'] == 'cancelled'
    assert preview._finish(key, False) is None
push(3)
walk('undo', 2)
walk('redo', 3)
print('INSPECTION PASS', per_tab)
