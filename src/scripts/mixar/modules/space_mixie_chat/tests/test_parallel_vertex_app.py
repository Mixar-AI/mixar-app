# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Indexed/co modeling against a real shared Main, with independent reopening."""
import json
import os
from pathlib import Path
import subprocess
import pytest

PREFIX = ['--background', '--factory-startup', '--disable-autoexec', '--', '--mixar-parallel-scripts']
PROBE = Path(__file__).with_name('parallel_vertex_scene_probe.py')
PROGRAM = '''
from time import thread_time
index = INDEX
started = thread_time()
checksum = index
for step in range(1000000):
    checksum = (checksum * 1664525 + step) & 0xffffffff
cpu = thread_time() - started
vertices = target.data.vertices
assert len(vertices) == 64
assert vertices[-1].index == 63
delta = vertices[0].co.copy()
delta.z = 0.25
for vertex in vertices:
    vertex.co.z = (vertex.index % 8) / 16 + index / 8
    vertex.co += delta
assert tuple(vertices[0].co) == (0, 0, index / 8 + 0.25)
common = shared.data.vertices[0].co
conflicts = 0
for step in range(20):
    done = False
    while not done:
        try:
            common.x += 0.125
            done = True
        except BlockingIOError:
            conflicts += 1
for bad in [64, -65]:
    try:
        vertices[bad]
    except IndexError:
        pass
    else:
        raise AssertionError('bad index accepted')
try:
    vertices[0].co = (0, 1)
except ValueError:
    pass
else:
    raise AssertionError('bad coordinates accepted')
try:
    vertices[0].co = (float('nan'), 0, 0)
except ValueError:
    pass
else:
    raise AssertionError('nonfinite coordinates accepted')
__result__ = {'cpu_seconds': cpu, 'checksum': checksum, 'cas_conflicts': conflicts}
'''

@pytest.fixture
def app(tmp_path):
    executable = os.environ.get('MIXAR_TEST_PARALLEL_APP')
    if not executable:
        pytest.skip('Set MIXAR_TEST_PARALLEL_APP to the experimental app')
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path/'resources'),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path/'history'))
    def run(name, args, expected=0):
        result = subprocess.run([executable, *args], env=env, text=True,
                                capture_output=True, timeout=120)
        (tmp_path/(name+'.log')).write_text(result.stdout + result.stderr)
        assert result.returncode == expected, result.stdout + result.stderr
    return run


def test_indexed_vertices_shared_updates_and_persistence(app, tmp_path):
    fixture = tmp_path/'fixture.blend'
    app('fixture', ['--background', '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '1', '--python', str(PROBE), '--', 'fixture', str(fixture)])
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'blend_file': str(fixture), 'scripts': [
        {'objects': {'target': f'Target{i}', 'shared': 'Shared'},
         'source': PROGRAM.replace('INDEX', str(i))} for i in range(10)]}))
    outputs = []
    for mode in ('gil', 'nogil'):
        output = tmp_path/mode
        app(mode, [*PREFIX, mode, str(manifest), str(output)])
        receipt = json.loads((output/'result.json').read_text())
        assert len(receipt['tasks']) == 10 and receipt['main_selection_preserved']
        assert receipt['undo_recorded'] and receipt['undo_error'] is None
        assert receipt['launch_error'] is None
        assert all(row['launched'] and row['execution_started'] for row in receipt['tasks'])
        # Object.data resolution may use Main; per-vertex work must not queue there.
        assert receipt['main_dispatch_executed'] <= 20
        assert all(row['status'] == 'success' and row['error'] is None for row in receipt['tasks'])
        assert all(len(row['affected_ids']) == 2 and all(item['geometry'] for item in row['affected_ids'])
                   for row in receipt['tasks'])
        ratio = sum(row['result']['cpu_seconds'] for row in receipt['tasks']) / receipt['worker_wall_seconds']
        (output/'overlap.json').write_text(json.dumps({'cpu_per_wall': ratio}))
        assert ratio > 1.25 if mode == 'nogil' else ratio <= 1.10
        outputs.append(str(output/'parallel-scripts.blend'))
    app('reopen', ['--background', '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '1', '--python', str(PROBE), '--', 'reopen',
                   str(tmp_path/'reopened'), *outputs])



def test_expired_coordinate_exception_preserves_partial_created_mesh(app, tmp_path):
    manifest = tmp_path/'partial.json'
    manifest.write_text(json.dumps({'scripts': [
        {'source': "import bpy\nbpy.ops.mesh.primitive_cube_add()\nvertex = bpy.context.active_object.data.vertices[0]\nvertex.co.z = 3\nraise ValueError(vertex.co)"},
        {'source': "import bpy\nbpy.ops.mesh.primitive_plane_add()\n__result__ = 42"}]}))
    output = tmp_path/'partial'
    app('partial', [*PREFIX, 'nogil', str(manifest), str(output)], expected=1)
    data = json.loads((output/'result.json').read_text())
    failed, peer = data['tasks']
    assert data['undo_recorded'] and data['undo_error'] is None
    assert failed['error']['type'] == 'ValueError'
    assert 'message unavailable' in failed['error']['message']
    assert len(failed['created_ids']) == 2 and failed['publication_error'] is None
    assert peer['status'] == 'success' and peer['result'] == 42
    app('partial-reopen', ['--background', '--factory-startup', '--disable-autoexec',
                          '--python-exit-code', '1', '--python', str(PROBE), '--',
                          'partial', str(output/'parallel-scripts.blend')])
