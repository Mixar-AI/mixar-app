# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""External declared roots after loading one real shared scene."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest

PREFIX = ['--background', '--factory-startup', '--disable-autoexec', '--', '--mixar-parallel-scripts']
PROBE = Path(__file__).with_name('parallel_existing_scene_probe.py')
PROGRAM = '''
import bpy
from mathutils import Matrix
from time import thread_time
index = INDEX
assert target.name == "Target" + str(index)
assert bpy.context.active_object is target
assert bpy.context.selected_objects == [target, shared]
started = thread_time()
checksum = index + 1
for step in range(1000000):
    checksum = (checksum * 1664525 + 1013904223 + step) & 0xffffffff
cpu = thread_time()-started
mesh, common = target.data, shared.data
for step in range(100):
    mesh.transform(Matrix.Translation((0.125, 0, 0)))
    common.transform(Matrix.Translation((0.125, 0, 0)))
target.location.z = index/8
__result__ = {'index': index, 'checksum': checksum, 'cpu_seconds': cpu}
'''


@pytest.fixture
def host(tmp_path):
    executable = os.environ.get('MIXAR_TEST_PARALLEL_APP')
    if not executable:
        pytest.skip('Set MIXAR_TEST_PARALLEL_APP to the experimental app')
    environment = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path/'resources'),
                       MIXAR_OPERATION_HISTORY_DIR=str(tmp_path/'history'))

    def run(name, args, expected=0):
        result = subprocess.run([executable, *args], env=environment, capture_output=True,
                                text=True, timeout=120)
        (tmp_path/f'{name}.log').write_text(result.stdout+result.stderr)
        assert result.returncode == expected, result.stdout+result.stderr
        assert 'FILE_AUTORUN_EXECUTED' not in result.stdout
        return result
    return run


def fixture_scene(host, tmp_path):
    fixture = tmp_path/'fixture'
    host('fixture', ['--background', '--factory-startup', '--disable-autoexec',
                     '--python-exit-code', '1', '--python', str(PROBE), '--', str(fixture), 'create'])
    return fixture


def test_external_independent_and_shared_existing_meshes(host, tmp_path):
    fixture = fixture_scene(host, tmp_path)
    original_hash = hashlib.sha256((fixture/'input.blend').read_bytes()).hexdigest()
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'blend_file': str(fixture/'input.blend'), 'scripts': [
        {'filename': f'existing-{i}.py', 'source': PROGRAM.replace('INDEX', str(i)),
         'objects': {'target': 'Target'+str(i), 'shared': 'SharedA' if i%2 == 0 else 'SharedB'}}
        for i in range(10)]}))
    outputs = []
    for mode in ('gil', 'nogil'):
        output = tmp_path/mode
        host(mode, [*PREFIX, mode, str(manifest), str(output)])
        result = json.loads((output/'result.json').read_text())
        assert result['main_selection_preserved'] and result['mesh_objects'] == 14
        assert result['gil_enabled'] is (mode == 'gil')
        assert len({row['native_thread_id'] for row in result['tasks']}) == 10
        for index, row in enumerate(result['tasks']):
            assert row['status'] == 'success' and row['error'] is None
            assert not row['created_ids'] and row['publication_error'] is None
            affected = {item['id']['name']: item for item in row['affected_ids']}
            assert set(affected) == {'Target'+str(index)+'Mesh', 'SharedAMesh', 'Target'+str(index)}
            assert affected['SharedAMesh']['geometry']
            assert affected['Target'+str(index)]['transform']
            checksum = index+1
            for step in range(1000000):
                checksum = (checksum * 1664525 + 1013904223 + step) & 0xffffffff
            assert row['result']['checksum'] == checksum
        ratio = sum(row['result']['cpu_seconds'] for row in result['tasks'])/result['worker_wall_seconds']
        (output/'overlap.json').write_text(json.dumps({'cpu_over_wall': ratio,
            'conflicts': sum(row['conflicts'] for row in result['tasks']), 'input_sha256': original_hash}))
        assert ratio <= 1.10 if mode == 'gil' else ratio > 1.25
        assert hashlib.sha256((fixture/'input.blend').read_bytes()).hexdigest() == original_hash
        outputs.append(str(output))
    host('reopen', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code',
                    '1', '--python', str(PROBE), '--', str(tmp_path/'reopened'), 'reopen', str(fixture), *outputs])


def test_invalid_existing_declarations_launch_no_scripts(host, tmp_path):
    fixture = fixture_scene(host, tmp_path)
    original_hash = hashlib.sha256((fixture/'input.blend').read_bytes()).hexdigest()
    for index, objects in enumerate(({'bad': 'Missing'}, {'a': 'Target0', 'b': 'Target0'},
                                    {'camera': 'FixtureCamera'}, {'keys': 'WithKeys'})):
        manifest, output = tmp_path/f'invalid-{index}.json', tmp_path/f'rejected-{index}'
        manifest.write_text(json.dumps({'blend_file': str(fixture/'input.blend'), 'scripts': [
            {'source': 'print("MUST_NOT_EXECUTE")', 'objects': {'target': 'Target0'}},
            {'source': 'pass', 'objects': objects}]}))
        result = host(f'invalid-{index}', [*PREFIX, 'nogil', str(manifest), str(output)], expected=1)
        assert not output.exists() and 'MUST_NOT_EXECUTE' not in result.stdout
        assert hashlib.sha256((fixture/'input.blend').read_bytes()).hexdigest() == original_hash


def test_existing_roots_survive_creation_and_partial_failure(host, tmp_path):
    fixture = fixture_scene(host, tmp_path)
    before = hashlib.sha256((fixture/'input.blend').read_bytes()).hexdigest()
    manifest, output = tmp_path/'partial-input.json', tmp_path/'partial'
    manifest.write_text(json.dumps({'blend_file': str(fixture/'input.blend'), 'scripts': [
        {'objects': {'target': 'Target0', 'shared': 'SharedA'}, 'active_object': 'shared', 'source': '''
import bpy
from mathutils import Matrix
assert bpy.context.active_object is shared
old_selection = bpy.context.selected_objects
bpy.ops.mesh.primitive_cube_add()
assert bpy.context.active_object is not shared
assert old_selection == [target, shared]
target.data.transform(Matrix.Translation((0.5, 0, 0)))
target.location.x = 17
raise ValueError('after-existing-edit')
'''},
        {'objects': {'target': 'Target1'}, 'source': '''
import bpy
from mathutils import Matrix
assert bpy.context.active_object is target
bpy.ops.mesh.primitive_plane_add()
target.data.transform(Matrix.Translation((0.25, 0, 0)))
__result__ = bpy.context.active_object
'''},
        {'source': 'import bpy\nbpy.data.objects["Untouched"].location.x = 5'},
        {'objects': {'target': 'Target2'}, 'active_object': None, 'source':
            'import bpy\nassert bpy.context.active_object is None\nassert bpy.context.selected_objects == [target]'},
    ]}))
    host('partial', [*PREFIX, 'nogil', str(manifest), str(output)], expected=1)
    data = json.loads((output/'result.json').read_text())
    failed, success, undeclared, inactive = data['tasks']
    assert failed['error'] == {'type': 'ValueError', 'message': 'after-existing-edit'}
    assert len(failed['created_ids']) == 2 and failed['publication_error'] is None
    assert success['status'] == inactive['status'] == 'success'
    assert len(success['created_ids']) == 2 and not inactive['created_ids']
    assert undeclared['error']['type'] == 'RuntimeError' and not undeclared['affected_ids']
    assert data['main_selection_preserved']
    assert hashlib.sha256((fixture/'input.blend').read_bytes()).hexdigest() == before
    host('partial-reopen', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code',
        '1', '--python', str(PROBE), '--', str(tmp_path/'partial-reopened'), 'partial', str(fixture), str(output)])
