# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real app proof of linked Object copies and independent Mesh copies."""
import json
import os
from pathlib import Path
import subprocess
import pytest

PROBE = Path(__file__).with_name('parallel_copy_scene_probe.py')
PREFIX = ['--background', '--factory-startup', '--disable-autoexec', '--', '--mixar-parallel-scripts']
PROGRAM = '''
import bpy
from mathutils import Matrix
from time import thread_time
shared = template.data
copy_mesh = shared.copy
linked = template.copy()
bpy.context.scene.collection.objects.link(linked)
linked.location = (INDEX%5*3-25, INDEX//5*3, 0)
mesh = copy_mesh()
unique = bpy.data.objects.new('Unique'+str(INDEX), mesh)
bpy.context.scene.collection.objects.link(unique)
unique.location = (INDEX%5*3, (INDEX//5+2)*3, 0)
snapshot_x = mesh.vertices[0].co.x
for vertex in mesh.vertices:
    x, y = vertex.index%16, vertex.index//16
    assert tuple(vertex.co) == (x/8+snapshot_x, y/8, 0)
    vertex.co = (x/8, y/8, x*(15-x)*y*(15-y)/4096+INDEX/8)
started = thread_time()
checksum = INDEX+1
for step in range(1000000):
    checksum = (checksum*1664525+1013904223+step) & 0xffffffff
cpu = thread_time()-started
for step in range(20):
    shared.transform(Matrix.Translation((0.125, 0, 0)))
assert linked.data is shared
__result__ = {'linked': linked.name, 'unique': unique.name, 'snapshot_x': snapshot_x,
              'cpu_seconds': cpu, 'checksum': checksum}
'''


@pytest.fixture
def app(tmp_path):
    executable = os.environ.get('MIXAR_TEST_PARALLEL_APP')
    if not executable:
        pytest.skip('Set MIXAR_TEST_PARALLEL_APP to the built experimental app')
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path/'resources'),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path/'history'))
    def run(name, args, expected=0):
        result = subprocess.run([executable, *args], env=env, text=True,
                                capture_output=True, timeout=120)
        (tmp_path/(name+'.log')).write_text(result.stdout+result.stderr)
        assert result.returncode == expected, result.stdout+result.stderr
    return run


def test_copied_meshes_shared_objects_overlap_and_persist(app, tmp_path):
    fixture = tmp_path/'fixture.blend'
    app('fixture', ['--background', '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '1', '--python', str(PROBE), '--', 'fixture', str(fixture)])
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'blend_file': str(fixture), 'scripts': [
        {'objects': {'template': 'Template'}, 'source': PROGRAM.replace('INDEX', str(i))}
        for i in range(10)]}))
    outputs = []
    for mode in ('gil', 'nogil'):
        output = tmp_path/mode
        app(mode, [*PREFIX, mode, str(manifest), str(output)])
        data = json.loads((output/'result.json').read_text())
        assert data['main_selection_preserved'] and data['undo_recorded'] and data['launch_error'] is None
        assert len(data['tasks']) == 10
        assert all(row['status'] == 'success' and len(row['created_ids']) == 3 for row in data['tasks'])
        for i, row in enumerate(data['tasks']):
            checksum = i+1
            for step in range(1000000):
                checksum = (checksum*1664525+1013904223+step) & 0xffffffff
            assert row['result']['checksum'] == checksum
            assert 0 <= row['result']['snapshot_x'] <= 25
        ratio = sum(row['result']['cpu_seconds'] for row in data['tasks'])/data['worker_wall_seconds']
        (output/'overlap.json').write_text(json.dumps({'cpu_per_wall': ratio})+'\n')
        assert ratio > 1.25 if mode == 'nogil' else ratio <= 1.10
        outputs.append(str(output))
    app('reopen', ['--background', '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '1', '--python', str(PROBE), '--', 'reopen',
                   str(tmp_path/'reopened'), *outputs])


def test_copy_root_budget_stops_before_extra_id(app, tmp_path):
    manifest = tmp_path/'budget.json'
    manifest.write_text(json.dumps({'scripts': [{'source': '''
import bpy
bpy.ops.mesh.primitive_cube_add()
mesh = bpy.context.active_object.data
for i in range(62):
    mesh.copy()
try:
    mesh.copy()
except RuntimeError:
    __result__ = 62
else:
    raise AssertionError('Copy exceeded root budget')
'''}]}))
    output = tmp_path/'budget'
    app('budget', [*PREFIX, 'nogil', str(manifest), str(output)])
    row = json.loads((output/'result.json').read_text())['tasks'][0]
    assert row['status'] == 'success' and row['result'] == 62 and len(row['created_ids']) == 64


def test_failed_script_retains_copied_objects(app, tmp_path):
    manifest = tmp_path/'partial.json'
    manifest.write_text(json.dumps({'scripts': [{'source': '''
import bpy
bpy.ops.mesh.primitive_cube_add()
source = bpy.context.active_object
obj = source.copy()
bpy.context.scene.collection.objects.link(obj)
obj.location.x = 4
mesh = source.data.copy()
unique = bpy.data.objects.new('UniquePartial', mesh)
bpy.context.scene.collection.objects.link(unique)
mesh.vertices[0].co.z = 9
raise ValueError('after-copy')
'''}]}))
    output = tmp_path/'partial'
    app('partial', [*PREFIX, 'nogil', str(manifest), str(output)], expected=1)
    row = json.loads((output/'result.json').read_text())['tasks'][0]
    assert row['error']['type'] == 'ValueError' and len(row['created_ids']) == 5
    app('partial-reopen', ['--background', '--factory-startup', '--disable-autoexec',
                          '--python-exit-code', '1', '--python', str(PROBE), '--',
                          'partial', str(output/'parallel-scripts.blend')])
