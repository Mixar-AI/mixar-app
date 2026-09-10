# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
import os
import pytest
from .support import successful
from .workloads import contention, setup, verify_contention


def test_seeded_shared_resources_context_and_reopen(real_app, workers, seed, mode):
    steps = int(os.environ.get('MIXAR_ACCEPTANCE_STEPS', '24'))
    fixture = real_app.folder / 'fixture.blend'
    real_app.python('fixture', setup(workers) + f'\nbpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})')
    records, expected = contention(workers, seed, steps)
    _, receipt, output = real_app.batch('contention', records, fixture=fixture, mode=mode)
    successful(receipt, workers, mode)
    assert len({t['native_thread_id'] for t in receipt['tasks']}) == workers
    for index, task in enumerate(receipt['tasks']):
        assert task['result'] == {'identity': index, 'steps': steps}
        assert task['stdout'] == f'WORKER {index}\n'
    scene = output / 'parallel-scripts.blend'
    real_app.python('independent-reopen', f'''
import bpy
bpy.ops.wm.open_mainfile(filepath={str(scene)!r}, use_scripts=False)
{verify_contention(workers, expected, steps)}
print('SHARED_STATE_AND_CONTEXT_VERIFIED')
''')


@pytest.mark.parametrize('count', [0, 65])
@pytest.mark.parametrize('mode', ['gil', 'nogil'])
def test_batch_capacity_rejection_never_executes_a_prefix(real_app, count, mode):
    records = [{'source': "print('MUST_NOT_EXECUTE')"} for _ in range(count)]
    _, receipt, output = real_app.batch('capacity', records, mode=mode, expected=(1,))
    assert receipt is None and not output.exists()
    log = (real_app.folder / 'capacity/process.log').read_text()
    # Exception tracebacks may echo source; only a bare output line counts.
    assert 'MUST_NOT_EXECUTE' not in log.splitlines()


@pytest.mark.parametrize('mode', ['gil', 'nogil'])
def test_maximum_batch_and_attributed_partial_failure(real_app, mode):
    records = [{'source': f'''import bpy
mesh=bpy.data.meshes.new('Mesh{i}')
mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0)],[],[(0,1,2)])
obj=bpy.data.objects.new('Object{i}',mesh)
bpy.context.scene.collection.objects.link(obj)
obj.location=({i},0,0)
''' + ("raise ValueError('intentional failure after mutation')" if i == 31 else f'__result__={i}')}
               for i in range(64)]
    _, receipt, output = real_app.batch('maximum', records, mode=mode, expected=(1,))
    assert len(receipt['tasks']) == 64
    for index, task in enumerate(receipt['tasks']):
        assert not task['serialization_error'] and not task['publication_error']
        if index == 31:
            assert task['error']['type']=='ValueError' and task['status']=='error'
        else:
            assert task['status']=='success' and task['result']==index
    assert receipt['undo_recorded'] and not receipt['undo_error']
    scene = output / 'parallel-scripts.blend'
    real_app.python('partial-reopen', f'''
import bpy
bpy.ops.wm.open_mainfile(filepath={str(scene)!r}, use_scripts=False)
assert len(bpy.context.scene.objects)==64
for i in range(64):
    obj=bpy.data.objects['Object'+str(i)]
    assert tuple(obj.location)==(i,0,0)
    assert len(obj.data.vertices)==3 and len(obj.data.polygons)==1
''')


@pytest.mark.parametrize('mode',['gil','nogil'])
@pytest.mark.parametrize('count',[32,33])
def test_creation_root_capacity_preserves_completed_geometry(real_app,mode,count):
    source=f'''import bpy
for i in range({count}):
    mesh=bpy.data.meshes.new('BoundMesh'+str(i))
    mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0)],[],[(0,1,2)])
    obj=bpy.data.objects.new('BoundObject'+str(i),mesh)
    bpy.context.scene.collection.objects.link(obj)
__result__={count}
'''
    _,receipt,output=real_app.batch('root-limit',[{'source':source}],mode=mode,
                                   expected=(0,) if count==32 else (1,))
    task=receipt['tasks'][0]
    if count==32:
        successful(receipt,1,mode)
    else:
        assert task['status']=='error' and task['error']['type']=='RuntimeError'
        assert 'creation root limit' in task['error']['message'].lower()
        assert receipt['undo_recorded'] and not receipt['undo_error']
    assert len(task['created_ids'])==64
    real_app.python('root-limit-reopen',f'''import bpy
bpy.ops.wm.open_mainfile(filepath={str(output/'parallel-scripts.blend')!r},use_scripts=False)
assert set(o.name for o in bpy.context.scene.objects)=={{'BoundObject'+str(i) for i in range(32)}}
for obj in bpy.context.scene.objects:
    assert len(obj.data.vertices)==3 and len(obj.data.polygons)==1
''')
