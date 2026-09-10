# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real worker materials, shared-property races, partial failures and saved RGB."""
import json
import os
from pathlib import Path
import subprocess

import pytest

PREFIX = ['--background', '--factory-startup', '--disable-autoexec', '--', '--mixar-parallel-scripts']
PROGRAM = '''
import bpy
from time import thread_time
index = INDEX
mat = bpy.data.materials.new('ParallelMaterial'+str(index))
mat.diffuse_color = (-1, 2, 0.25, 1)
assert mat.diffuse_color == (0, 2, 0.25, 1)
mat.roughness = -1
mat.metallic = 2
assert mat.roughness == 0 and mat.metallic == 1
mat.diffuse_color = ((index+1)/16, (10-index)/16, 0.25, 1)
mat.roughness = (index+1)/16
mat.metallic = index/16
before = mat.diffuse_color
try:
    mat.diffuse_color = (float('nan'), 0, 0, 1)
except ValueError:
    pass
else:
    raise AssertionError('Nonfinite color accepted')
assert mat.diffuse_color == before
assert bpy.data.materials[mat.name] is mat
assert bpy.data.materials.get(mat.name) is mat
assert bpy.data.materials.get('Absent material') is None
bpy.ops.mesh.primitive_cube_add(size=1, location=(index%5*2, index//5*2, 0))
obj = bpy.context.active_object
obj.data.materials.append(mat)
shared = bpy.data.materials.get('SharedMaterial')
obj.data.materials.append(material=shared)
assert len(obj.data.materials) == 2
assert obj.data.materials[0] is mat and obj.data.materials[-1] is shared
shared = obj.data.materials[1]
started = thread_time()
for step in range(2000):
    shared.diffuse_color = (index/16,)*4
    color = shared.diffuse_color
    assert color[0] == color[1] == color[2] == color[3]
    if index == 0:
        shared.roughness = 0.75
    if index == 1:
        shared.metallic = 0.625
material_cpu = thread_time()-started
started = thread_time()
checksum = index+1
for step in range(1000000):
    checksum = (checksum * 1664525 + 1013904223 + step) & 0xffffffff
cpu = thread_time()-started
__result__ = {'object': obj, 'material': mat, 'index': index, 'cpu_seconds': cpu,
              'material_cpu_seconds': material_cpu, 'checksum': checksum}
'''


@pytest.fixture
def app(tmp_path):
    executable = os.environ.get('MIXAR_TEST_PARALLEL_APP')
    if not executable:
        pytest.skip('Set MIXAR_TEST_PARALLEL_APP to the experimental build')
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path/'resources'),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path/'history'))
    def run(name, args, expected=0):
        value = subprocess.run([executable, *args], env=env, capture_output=True, text=True, timeout=150)
        (tmp_path/f'{name}.log').write_text(value.stdout+value.stderr)
        assert value.returncode == expected, value.stdout+value.stderr
        return value
    return run


def test_material_workers_overlap_share_and_reopen(app, tmp_path):
    fixture = tmp_path/'fixture.blend'
    code = ("import bpy\nfor obj in list(bpy.data.objects): bpy.data.objects.remove(obj, do_unlink=True)\n"
            "for mat in list(bpy.data.materials): bpy.data.materials.remove(mat)\n"
            "bpy.data.materials.new('SharedMaterial').use_fake_user = True\n"
            f"bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})")
    app('fixture', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1', '--python-expr', code])
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'blend_file': str(fixture), 'scripts': [
        {'filename': f'material-{i}.py', 'source': PROGRAM.replace('INDEX', str(i))} for i in range(10)]}))
    outputs = []
    for mode in ('gil', 'nogil'):
        output = tmp_path/mode
        app(mode, [*PREFIX, mode, str(manifest), str(output)])
        data = json.loads((output/'result.json').read_text())
        rows = data['tasks']
        assert len(rows) == len({row['native_thread_id'] for row in rows}) == 10
        assert all(row['status'] == 'success' and row['publication_error'] is None for row in rows)
        assert all(len(row['created_ids']) == 3 and row['serialization_error'] is None for row in rows)
        for row in rows:
            assert {r['id']['id_type'] for r in row['affected_ids'] if r['shading']} == {'Material'}
            assert any(r['id']['name'] == 'SharedMaterial' and r['shading'] for r in row['affected_ids'])
        ratio = sum(row['result']['cpu_seconds'] for row in rows)/data['worker_wall_seconds']
        (output/'overlap.json').write_text(json.dumps({'pure_python_cpu_over_batch_wall': ratio,
            'material_cpu_seconds': sum(row['result']['material_cpu_seconds'] for row in rows),
            'conflicts': sum(row['conflicts'] for row in rows)}))
        assert ratio < 1.1 if mode == 'gil' else ratio > 1.25
        outputs.append(str(output))
    probe = Path(__file__).with_name('parallel_material_reopen_probe.py')
    app('reopen', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1',
                   '--python', str(probe), '--', str(tmp_path/'reopened'), *outputs])
    from PIL import Image
    a, b = (Image.open(tmp_path/'reopened'/f'{mode}.png').convert('RGB') for mode in ('gil','nogil'))
    assert a.size == b.size and a.tobytes() == b.tobytes()


def test_material_partial_failure_and_binding_limits(app, tmp_path):
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'scripts': [
        {'source': "import bpy\nmat = bpy.data.materials.new('PartialMaterial')\nmat.roughness = 0.25\nbpy.ops.mesh.primitive_cube_add()\nbpy.context.active_object.data.materials.append(mat)\nraise ValueError('partial material')"},
        {'source': "import bpy\nbpy.ops.mesh.primitive_cube_add()\nobj=bpy.context.active_object\ncount=0\ntry:\n    for i in range(65):\n        mat=bpy.data.materials.new('BudgetMaterial')\n        obj.data.materials.append(mat)\n        count+=1\nexcept RuntimeError:\n    pass\n__result__=count"},
    ]}))
    output = tmp_path/'partial'
    app('partial', [*PREFIX, 'nogil', str(manifest), str(output)], expected=1)
    rows = json.loads((output/'result.json').read_text())['tasks']
    assert rows[0]['error'] == {'type':'ValueError', 'message':'partial material'}
    assert len(rows[0]['created_ids']) == 3 and any(r['id_type'] == 'Material' for r in rows[0]['created_ids'])
    assert rows[1]['status'] == 'success' and rows[1]['result'] == 62 and len(rows[1]['created_ids']) == 64
    path = output/'parallel-scripts.blend'
    app('partial-reopen', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1',
        '--python-expr', f"import bpy\nbpy.ops.wm.open_mainfile(filepath={str(path)!r})\nassert bpy.data.materials['PartialMaterial'].roughness == 0.25\nassert len([m for m in bpy.data.materials if m.name.startswith('BudgetMaterial')]) == 62"])


def test_linked_and_override_material_writes_are_rejected(app, tmp_path):
    library, fixture = tmp_path/'library.blend', tmp_path/'fixture.blend'
    setup = f'''
import bpy
mat = bpy.data.materials.new('LinkedMaterial')
mat.diffuse_color = (0.125, 0.25, 0.5, 1)
mat.roughness = 0.125
mat.metallic = 0.25
bpy.data.libraries.write({str(library)!r}, {{mat}})
bpy.data.materials.remove(mat)
with bpy.data.libraries.load({str(library)!r}, link=True) as (source, target):
    target.materials = ['LinkedMaterial']
linked = target.materials[0]
override = linked.override_create(remap_local_usages=False)
override.name = 'OverrideMaterial'
assert linked.library and override.override_library and not override.library
obj = bpy.data.objects['Cube']
obj.data.materials.append(linked)
obj.data.materials.append(override)
bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})
'''
    app('library-fixture', ['--background', '--factory-startup', '--disable-autoexec',
        '--python-exit-code', '1', '--python-expr', setup])
    program = '''
import bpy
mat = bpy.data.materials.get(NAME)
before = (mat.diffuse_color, mat.roughness, mat.metallic)
assert before == ((0.125, 0.25, 0.5, 1), 0.125, 0.25)
rejected = 0
try:
    mat.diffuse_color = (1, 1, 1, 1)
except RuntimeError:
    rejected += 1
try:
    mat.roughness = 0.5
except RuntimeError:
    rejected += 1
try:
    mat.metallic = 0.5
except RuntimeError:
    rejected += 1
assert (mat.diffuse_color, mat.roughness, mat.metallic) == before
__result__ = rejected
'''
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'blend_file': str(fixture), 'scripts': [
        {'source': program.replace('NAME', repr(name))}
        for name in ('LinkedMaterial', 'OverrideMaterial')]}))
    output = tmp_path/'protected'
    app('protected', [*PREFIX, 'nogil', str(manifest), str(output)])
    rows = json.loads((output/'result.json').read_text())['tasks']
    assert len(rows) == 2
    assert all(row['status'] == 'success' and row['result'] == 3 for row in rows)
    assert all(not row['affected_ids'] and not row['created_ids'] for row in rows)
