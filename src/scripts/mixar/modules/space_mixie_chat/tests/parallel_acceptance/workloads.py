# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Seeded workloads with exact dyadic arithmetic and independent final oracles."""
import random

VERTICES = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]


def setup(workers):
    return f'''
import bpy
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
shared = bpy.data.meshes.new('SharedMesh')
shared.from_pydata({VERTICES!r}, [], [(0,1,2,3)])
mat = bpy.data.materials.new('SharedMaterial')
shared.materials.append(mat)
for i in range({workers}):
    mesh = bpy.data.meshes.new('PrivateMesh'+str(i))
    mesh.from_pydata({VERTICES!r}, [], [(0,1,2,3)])
    for name, data in [('Local'+str(i), mesh), ('Linked'+str(i), shared)]:
        obj = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(obj)
bpy.context.view_layer.objects.active = bpy.data.objects['Local0']
bpy.data.objects['Local0'].select_set(True)
'''


def contention(workers, seed, steps):
    rng = random.Random(seed)
    records, expected = [], []
    for index in range(workers):
        deltas = [rng.choice((-4, -2, -1, 1, 2, 4)) / 128 for _ in range(steps)]
        expected.append(sum(deltas))
        source = f'''
import bpy
from mathutils import Matrix
identity = {index}
assert bpy.context.active_object is local
assert bpy.context.object is local
assert set(x.name for x in bpy.context.selected_objects) == {{'Local{index}', 'Linked{index}'}}
mat = bpy.data.materials.get('SharedMaterial')
for step, delta in enumerate({deltas!r}):
    assert identity == {index}
    local.data.transform(Matrix.Translation((delta,0,0)))
    shared.data.transform(Matrix.Translation((0,0,delta)))
    local.location = ({index}*2,0,step/128)
    assert abs(shared.data.vertices[0].co.z) <= {workers*steps/32}
    shade = ({index}%8)/8
    mat.diffuse_color = (shade,shade,shade,shade)
    snapshot = mat.diffuse_color
    assert snapshot[0] == snapshot[1] == snapshot[2] == snapshot[3]
    assert bpy.context.active_object is local
print('WORKER', identity)
__result__ = {{'identity': identity, 'steps': {steps}}}
'''
        records.append({'source': source, 'filename': f'seed-{seed}-worker-{index}.py',
                        'objects': {'local': f'Local{index}', 'shared': f'Linked{index}'},
                        'active_object': 'local'})
    return records, expected


def verify_contention(workers, expected, steps):
    return f'''
expected = {expected!r}
assert len(bpy.context.scene.objects) == {workers*2}
shared = bpy.data.meshes['SharedMesh']
for i, delta in enumerate(expected):
    obj = bpy.data.objects['Local'+str(i)]
    assert tuple(obj.location) == (i*2,0,({steps}-1)/128)
    assert len(obj.data.vertices)==4 and len(obj.data.polygons)==1
    for vertex, original in zip(obj.data.vertices, {VERTICES!r}):
        assert tuple(vertex.co) == (original[0]+delta, original[1], original[2])
    linked = bpy.data.objects['Linked'+str(i)]
    assert linked.data is shared
    assert tuple(linked.location) == (0,0,0)
for vertex, original in zip(shared.vertices, {VERTICES!r}):
    assert tuple(vertex.co) == (original[0],original[1],sum(expected))
assert bpy.context.active_object.name == 'Local0'
assert [obj.name for obj in bpy.context.selected_objects] == ['Local0']
assert len(set(shared.materials[0].diffuse_color)) == 1
'''
