# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real external source batches, distinct from the native fixed diagnostic."""
import json
import os
from pathlib import Path
import subprocess

import pytest

PREFIX = ['--background', '--factory-startup', '--disable-autoexec', '--',
          '--mixar-parallel-scripts']
PROGRAM = '''
import bpy
from mathutils import Matrix
from time import thread_time
index = INDEX
started = thread_time()
checksum = index + 1
for step in range(1000000):
    checksum = (checksum * 1664525 + 1013904223 + step) & 0xffffffff
cpu = thread_time() - started
if index % 2 == 0:
    mesh = bpy.data.meshes.new('ExternalMesh' + str(index))
    mesh.from_pydata([(x/8, y/8, 0) for y in range(32) for x in range(32)], [],
                    [(y*32+x, y*32+x+1, (y+1)*32+x+1, (y+1)*32+x)
                     for y in range(31) for x in range(31)])
    obj = bpy.data.objects.new('ExternalObject' + str(index), mesh)
    bpy.context.scene.collection.objects.link(obj)
else:
    bpy.ops.mesh.primitive_cube_add(size=2)
    obj = bpy.context.active_object
    mesh = obj.data
    assert bpy.context.selected_objects == [obj]
obj.location = (index%5*6, index//5*6, index/8)
for step in range(100):
    mesh.transform(Matrix.Translation((0.125, 0, 0)))
print('EXTERNAL', index, checksum)
__result__ = {'object': obj, 'index': index, 'checksum': checksum, 'cpu_seconds': cpu}
'''


@pytest.fixture
def app(tmp_path):
    executable = os.environ.get('MIXAR_TEST_PARALLEL_APP')
    if not executable:
        pytest.skip('Set MIXAR_TEST_PARALLEL_APP to the experimental app')
    environment = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path/'resources'),
                       MIXAR_OPERATION_HISTORY_DIR=str(tmp_path/'history'))

    def run(name, args, expected=0):
        result = subprocess.run([executable, *args], env=environment, capture_output=True,
                                text=True, timeout=120)
        (tmp_path/f'{name}.log').write_text(result.stdout + result.stderr)
        assert result.returncode == expected, result.stdout + result.stderr
        return result
    return run


def test_external_sources_overlap_and_persist(app, tmp_path):
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'scripts': [
        {'source': PROGRAM.replace('INDEX', str(i)), 'filename': f'generated-object-{i}.py'}
        for i in range(10)]}))
    outputs = []
    for mode in ('gil', 'nogil'):
        output = tmp_path/mode
        app(mode, [*PREFIX, mode, str(manifest), str(output)])
        data = json.loads((output/'result.json').read_text())
        assert data['gil_enabled'] is (mode == 'gil')
        assert data['startup_scripts_skipped'] and data['mesh_objects'] == 10
        assert len({row['native_thread_id'] for row in data['tasks']}) == 10
        cpu = 0
        for index, row in enumerate(data['tasks']):
            assert row['status'] == 'success' and row['error'] is None
            assert row['publication_error'] is None and row['serialization_error'] is None
            assert len(row['created_ids']) == 2
            assert row['filename'] == f'generated-object-{index}.py'
            checksum = index + 1
            for step in range(1000000):
                checksum = (checksum * 1664525 + 1013904223 + step) & 0xffffffff
            assert row['result']['checksum'] == checksum
            assert row['stdout'] == f'EXTERNAL {index} {checksum}\n'
            cpu += row['result']['cpu_seconds']
        ratio = cpu/data['worker_wall_seconds']
        (output/'overlap.json').write_text(json.dumps({'cpu_over_wall': ratio}))
        assert ratio <= 1.10 if mode == 'gil' else ratio > 1.25
        outputs.append(str(output))
    probe = Path(__file__).with_name('parallel_external_reopen_probe.py')
    app('reopen', ['--background', '--factory-startup', '--disable-autoexec',
                  '--python-exit-code', '1', '--python', str(probe), '--',
                  str(tmp_path/'reopened'), *outputs])


def test_admission_precedes_every_script_and_runtime_errors_are_attributed(app, tmp_path):
    manifest = tmp_path/'admission.json'
    manifest.write_text(json.dumps({'scripts': [{'source': 'print("MUST_NOT_RUN")'},
                                                 {'source': 'import ctypes'}]}))
    output = tmp_path/'rejected'
    result = app('admission', [*PREFIX, 'nogil', str(manifest), str(output)], expected=1)
    assert not output.exists() and 'MUST_NOT_RUN' not in result.stdout
    manifest = tmp_path/'runtime.json'
    manifest.write_text(json.dumps({'scripts': [
        {'source': "import bpy\nbpy.ops.mesh.primitive_cube_add()\nraise ValueError('partial')"},
        {'source': "import bpy\nbpy.ops.mesh.primitive_plane_add()\n__result__ = 42"},
        {'source': 'open("must-not-exist", "w")'},
        {'source': 'import bpy\nbpy.ops.mesh.primitive_cube_add(size=-1)'},
        {'source': 'import bpy\nbpy.ops.mesh.primitive_plane_add(enter_editmode=True)'},
    ]}))
    output = tmp_path/'partial'
    app('partial', [*PREFIX, 'nogil', str(manifest), str(output)], expected=1)
    receipt = json.loads((output/'result.json').read_text())
    rows = receipt['tasks']
    assert rows[0]['error'] == {'type': 'ValueError', 'message': 'partial'}
    assert len(rows[0]['created_ids']) == 2
    assert rows[1]['result'] == 42 and rows[1]['status'] == 'success'
    assert rows[2]['error']['type'] == 'NameError'
    assert rows[3]['error']['type'] == rows[4]['error']['type'] == 'ValueError'
    assert all(not row['created_ids'] for row in rows[2:])
    assert receipt['mesh_objects'] == 2 and (output/'parallel-scripts.blend').exists()


@pytest.mark.parametrize('case', ['relative_input', 'relative_output', 'extra', 'mixed'])
def test_external_cli_rejects_invalid_invocation(app, tmp_path, case):
    args = [*PREFIX, 'nogil', str(tmp_path/'input.json'), str(tmp_path/'out')]
    if case == 'relative_input':
        args[-2] = 'input.json'
    elif case == 'relative_output':
        args[-1] = 'out'
    elif case == 'extra':
        args += ['--python-expr', 'raise AssertionError()']
    else:
        args[-2] = '--mixar-parallel-diagnostic'
    app(case, args, expected=2)
    assert not (tmp_path/'out').exists()


def test_external_deadline_and_escaped_result_do_not_hide_saved_work(app, tmp_path):
    manifest = tmp_path/'deadline.json'
    manifest.write_text(json.dumps({'timeout_seconds': 1, 'scripts': [
        {'source': 'while True:\n    pass'},
        {'source': 'import bpy\nbpy.ops.mesh.primitive_plane_add()\n__result__ = print'},
        {'source': 'from mathutils import Matrix\nMatrix.x = 42'},
    ]}))
    output = tmp_path/'deadline'
    app('deadline', [*PREFIX, 'nogil', str(manifest), str(output)], expected=1)
    receipt = json.loads((output/'result.json').read_text())
    loop, escaped, readonly = receipt['tasks']
    assert loop['error']['type'] == 'TimeoutError'
    assert escaped['status'] == 'success' and escaped['serialization_error'] is not None
    assert len(escaped['created_ids']) == 2
    assert readonly['error']['type'] == 'AttributeError' and not readonly['created_ids']
    assert receipt['mesh_objects'] == 1 and (output/'parallel-scripts.blend').exists()



def test_source_host_wrapper_rejects_normal_startup_before_callback(app, tmp_path):
    probe = tmp_path / 'host-entry.py'
    probe.write_text("""
import _bpy, threading
called, rejected, errors = [], [], []
def attempt():
    try:
        _bpy._mixar_task_source_session(lambda: called.append(True))
    except RuntimeError:
        rejected.append(True)
    except BaseException as error:
        errors.append(error)
attempt()
thread = threading.Thread(target=attempt)
thread.start()
thread.join(timeout=5)
assert not thread.is_alive()
assert not called and not errors and len(rejected) == 2
print('SOURCE_HOST_NORMAL_ENTRY_REJECTED')
""")
    result = app('host-entry', ['--background', '--factory-startup', '--disable-autoexec',
                                '--python-exit-code', '1', '--python', str(probe)])
    assert 'SOURCE_HOST_NORMAL_ENTRY_REJECTED' in result.stdout
