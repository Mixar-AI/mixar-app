# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run in background Blender with factory settings and Python error exit enabled."""
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkout
preview = checkout.load()
import oracle
from mixar.modules.space_mixie_chat.core import inspection_preview, render_scene

context = bpy.context
scene = context.scene
cube = bpy.data.objects['Cube']
mesh = cube.data


def add(name, x=0, y=0, size=1, parent=None, data=mesh, collection=scene.collection):
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    obj.location = x, y, 0
    obj.scale = (size,) * 3
    obj.parent = parent
    return obj


def pixels(copy):
    import tempfile
    from array import array
    with tempfile.TemporaryDirectory() as tmp:
        copy.render.filepath = str(Path(tmp) / 'frame.png')
        copy.render.image_settings.file_format = 'PNG'
        copy.cycles.device = 'CPU'
        assert 'FINISHED' in bpy.ops.render.render(scene=copy.name, write_still=True)
        image = bpy.data.images.load(copy.render.filepath)
        try:
            data = array('f', [0]) * len(image.pixels)
            image.pixels.foreach_get(data)
            assert len(set(data)) > 4
            return data
        finally:
            bpy.data.images.remove(image)


def state():
    return (scene.camera, scene.world, scene.render.engine, context.view_layer.objects.active,
            [(o.name, o.hide_render, o.hide_get(), o.select_get()) for o in scene.objects])


def run(cls, params, render):
    before = state()
    copy = render_scene.create(scene, inspection=True)
    restore = []

    def apply(owner, attr, value):
        if isinstance(owner, bpy.types.Object):
            assert cls is oracle.Inspection
            restore.append((owner, attr, getattr(owner, attr)))
        setattr(owner, attr, value)

    rig = cls(scene, copy, params, apply)
    try:
        try:
            rig.prepare(context)
        except ValueError as exc:
            assert str(exc) == 'inspection_focus_not_found'
            return str(exc)
        if cls is not oracle.Inspection:
            assert state() == before
        result = dict(status='done', render=dict(engine=copy.render.engine,
                      width=copy.render.resolution_x, height=copy.render.resolution_y), image_url='data:,png')
        camera = copy.camera
        gate = list(map(tuple, camera.matrix_world)), camera.data.ortho_scale, camera.data.clip_end
        image = pixels(copy) if render else None
        rig.finish(result)
        return result, gate, image
    finally:
        for owner, attr, value in restore:
            setattr(owner, attr, value)
        render_scene.remove_inspection(copy, rig)
        assert before == state()


def compare(render=False, **options):
    params = dict(dict(width=970, height=721, view='hero', shading='solid'), **options)
    # Read the edited state first. The oracle itself flushes before framing.
    actual = run(inspection_preview.Inspection, params, render)
    context.view_layer.update()
    expected = run(oracle.Inspection, params, render)
    assert actual[:2] == expected[:2], (actual[:2], expected[:2])
    assert actual == expected, 'pixel mismatch'
    print('Matched', params, 'including pixels' if render else '', flush=True)


for i in range(35):
    o = add('A' + str(i), (i % 6 - 3) * 2.01, (i // 6 - 3) * 2)
    o.rotation_euler.z = .19 * i
compare()
# A pending transform creates a new contact and moves the framing target.
bpy.data.objects['A1'].location = cube.location
compare(focus_objects=['A1'], include_touching=True)
compare(view='front', focus_objects=['A1', 'A10', 'A12', 'A1', 'unknown'])
compare(view='camera')
compare(view='front', shading='material', width=128, height=96,
        focus_objects=['A1', 'A10'], include_touching=False, render=True)
compare(focus_objects=['Missing'])
scene.camera.data.type = 'ORTHO'
scene.camera.data.shift_x = .01
compare(view='camera')
root = add('Assembly', data=None)
child = add('Local', parent=root)
parent = root
for i in range(80):
    parent = add('E', data=None, parent=parent)
add('Nested', 2, parent=parent)
add('Unrendered', 3, parent=root).hide_render = True
add('Invisible', 1).hide_viewport = True
add('_rv_helper', 1)
add('Room', size=12)
group = bpy.data.collections.new('Instances')
add('Piece', 2, collection=group)
owner = add('Instance', -2, data=None)
owner.instance_type = 'COLLECTION'
owner.instance_collection = group
context.view_layer.update()
cube.hide_set(True)
compare(hide_shells=True)
compare(focus_objects=['Local', 'Assembly', 'E', 'Assembly', 'Invisible', 'Unrendered'],
        shading='material', view='top', hide_shells=True)
compare(focus_objects=['Instance'], include_touching=False)
compare(focus_objects=['Assembly', 'Instance'], view='mark:Camera', hide_shells=True)
compare(view='front', focus_point=[0, 0, 0])
add('Prefix', 2, -3)
add('Prefix.001', 2, -3)
compare(focus_objects=['Prefix.001', 'Prefix'], include_touching=False)
add('Cross-scene child', parent=root, collection=group)
compare(focus_objects=['Assembly'], hide_shells=True)

compare(shading='material', focus_objects=['Instance'], hide_shells=True,
        width=128, height=96, render=True)
if '--workbench' in sys.argv:
    compare(view='front', shading='solid', width=128, height=96, focus_objects=['Assembly'],
            hide_shells=True, render=True)
print('All inspections matched')

# The worker owns the whole document and can restrict it in bulk.
from mixar.modules.space_mixie_chat.core import inspection_capture
import numpy as np
hidden = np.array([child.session_uid], dtype='=u4').tobytes()
inspection_capture.restrict(scene, scene, hidden, [])
assert child.hide_render and bpy.data.objects['Unrendered'].hide_render
assert not owner.hide_render
print('Worker visibility matched')
print('INSPECTION PASS')
