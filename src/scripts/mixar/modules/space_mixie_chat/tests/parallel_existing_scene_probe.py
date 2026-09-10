# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Existing-scene fixture and independent native reopen/render verification."""
from array import array
import hashlib
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector


def coordinates(shift=0):
    return array('f', (v for y in range(32) for x in range(32)
                      for v in (x/8+shift, y/8, (x%3)*(y%4)/32)))


def faces():
    return [(y*32+x, y*32+x+1, (y+1)*32+x+1, (y+1)*32+x)
            for y in range(31) for x in range(31)]


def values(mesh):
    result = array('f', [0]) * (len(mesh.vertices)*3)
    mesh.vertices.foreach_get('co', result)
    return result


def fingerprint(obj):
    result = {'type': obj.type, 'location': list(obj.location),
              'rotation': list(obj.rotation_euler), 'scale': list(obj.scale)}
    if obj.type == 'MESH':
        result.update(vertices=hashlib.sha256(values(obj.data).tobytes()).hexdigest(),
                      faces=[list(face.vertices) for face in obj.data.polygons])
    return result


def make_object(name, location, mesh=None):
    if mesh is None:
        mesh = bpy.data.meshes.new(name+'Mesh')
        coords = coordinates()
        mesh.from_pydata([coords[i:i+3] for i in range(0, len(coords), 3)], [], faces())
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    return obj


def create(output):
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for index in range(10):
        make_object('Target'+str(index), (index%5*6, index//5*6, 0))
    shared = make_object('SharedA', (-125, 14, 0))
    make_object('SharedB', (-117, 14, 0), shared.data)
    untouched = make_object('Untouched', (16, 14, 0))
    keys = make_object('WithKeys', (0, 0, 0))
    keys.shape_key_add(name='Basis')
    keys.hide_render = True
    camera = bpy.data.objects.new('FixtureCamera', bpy.data.cameras.new('FixtureCamera'))
    bpy.context.scene.collection.objects.link(camera)
    bpy.context.scene.camera = camera
    shared.select_set(True)
    untouched.select_set(True)
    bpy.context.view_layer.objects.active = untouched
    text = bpy.data.texts.new('parallel_autorun.py')
    text.write("import bpy\nbpy.context.scene['FILE_AUTORUN_RAN'] = True\nprint('FILE_AUTORUN_EXECUTED')\n")
    text.use_module = True
    reference = {'objects': {obj.name: fingerprint(obj) for obj in bpy.context.scene.objects},
                 'selected': sorted(obj.name for obj in bpy.context.selected_objects),
                 'active': bpy.context.active_object.name}
    bpy.ops.wm.save_as_mainfile(filepath=str(output/'input.blend'))
    (output/'reference.json').write_text(json.dumps(reference, indent=2)+'\n')


def render(output):
    scene = bpy.context.scene
    objects = [obj for obj in scene.objects if obj.type == 'MESH' and not obj.hide_render]
    palette = ((.12,.55,.8,1),(.85,.22,.12,1),(.18,.65,.35,1),(.65,.25,.8,1),(.9,.6,.12,1))
    for index, obj in enumerate(objects):
        obj.color = palette[index % len(palette)]
    points = [obj.matrix_world @ Vector(corner) for obj in objects for corner in obj.bound_box]
    minimum = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    maximum = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    target = (minimum+maximum)/2
    camera = scene.camera
    camera.location = target+Vector((0, -32, 38))
    camera.rotation_euler = (target-camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = 46
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x, scene.render.resolution_y = 1440, 810
    scene.render.resolution_percentage = 100
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'OBJECT'
    scene.display.shading.show_shadows = True
    scene.display.shading.show_cavity = True
    scene.display.shading.cavity_type = 'BOTH'
    scene.display.shading.background_type = 'WORLD'
    scene.world.color = (.035,.035,.035)
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(output/'existing-scene.png')
    bpy.ops.render.render(write_still=True)
    assert (output/'existing-scene.png').stat().st_size > 10000
    bpy.ops.wm.save_as_mainfile(filepath=str(output/'existing-scene-preview.blend'))


def reopen(output, fixture, sources):
    reference = json.loads((fixture/'reference.json').read_text())
    verified = []
    for source in sources:
        bpy.ops.wm.open_mainfile(filepath=str(source/'parallel-scripts.blend'), use_scripts=False, load_ui=False)
        scene = bpy.context.scene
        assert not scene.get('FILE_AUTORUN_RAN', False)
        assert {obj.name for obj in scene.objects} == set(reference['objects'])
        assert bpy.context.active_object.name == reference['active']
        assert sorted(obj.name for obj in bpy.context.selected_objects) == reference['selected']
        for index in range(10):
            obj = scene.objects['Target'+str(index)]
            assert values(obj.data) == coordinates(12.5)
            assert tuple(obj.location) == (index%5*6, index//5*6, index/8)
        assert scene.objects['SharedA'].data is scene.objects['SharedB'].data
        assert values(scene.objects['SharedA'].data) == coordinates(125)
        for name in ('Untouched', 'WithKeys', 'FixtureCamera'):
            assert fingerprint(scene.objects[name]) == reference['objects'][name]
        for obj in scene.objects:
            if obj.type == 'MESH':
                assert not obj.data.validate(verbose=False)
                assert [tuple(face.vertices) for face in obj.data.polygons] == faces()
                assert tuple(obj.rotation_euler) == (0, 0, 0) and tuple(obj.scale) == (1, 1, 1)
        for name in ('SharedA', 'SharedB'):
            assert list(scene.objects[name].location) == reference['objects'][name]['location']
        verified.append({'source': str(source), 'exact_geometry': True, 'shared_mesh_accumulation': 125,
                         'main_selection_preserved': True, 'undeclared_objects_unchanged': True,
                         'embedded_text_not_executed': True, 'objects': len(scene.objects)})
    bpy.context.view_layer.update()
    render(output)
    (output/'result.json').write_text(json.dumps({'verified': verified, 'render_after_join': True}, indent=2)+'\n')


def partial(output, fixture, source):
    reference = json.loads((fixture/'reference.json').read_text())
    bpy.ops.wm.open_mainfile(filepath=str(source/'parallel-scripts.blend'), use_scripts=False, load_ui=False)
    scene = bpy.context.scene
    assert not scene.get('FILE_AUTORUN_RAN', False)
    assert bpy.context.active_object.name == reference['active']
    assert sorted(obj.name for obj in bpy.context.selected_objects) == reference['selected']
    assert values(scene.objects['Target0'].data) == coordinates(0.5)
    assert tuple(scene.objects['Target0'].location) == (17, 0, 0)
    assert values(scene.objects['Target1'].data) == coordinates(0.25)
    assert len(scene.objects) == len(reference['objects']) + 2
    for name in reference['objects']:
        if name not in ('Target0', 'Target1'):
            assert fingerprint(scene.objects[name]) == reference['objects'][name]
    for name in ('Cube', 'Plane'):
        assert name in scene.objects and not scene.objects[name].data.validate(verbose=False)
    (output/'result.json').write_text(json.dumps({'partial_edits_retained': True,
        'successful_peer_retained': True, 'original_roots_usable_after_creation': True,
        'undeclared_objects_unchanged': True, 'main_selection_preserved': True})+'\n')


args = sys.argv[sys.argv.index('--')+1:]
output, mode = Path(args[0]), args[1]
output.mkdir(parents=True, exist_ok=False)
assert sys._is_gil_enabled()
if mode == 'create':
    create(output)
elif mode == 'partial':
    partial(output, Path(args[2]), Path(args[3]))
else:
    assert mode == 'reopen'
    reopen(output, Path(args[2]), [Path(path) for path in args[3:]])
print('MIXAR_EXISTING_SCENE_PROBE_PASSED')
