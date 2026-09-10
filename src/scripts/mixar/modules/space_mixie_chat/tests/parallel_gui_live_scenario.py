# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live GUI source creation, CPU overlap, visible frames and persistence."""
import json
from pathlib import Path

PROGRAM = '''
import bpy
from time import thread_time
bpy.ops.mesh.primitive_cube_add(size=1, location=(INDEX%5*2, INDEX//5*2, 0))
obj = bpy.context.active_object
obj.scale.z = 1+INDEX/8
started = thread_time()
checksum = 0
while thread_time()-started < 8:
    for step in range(10000):
        checksum = (checksum + step*step) % 1000003
cpu = thread_time()-started
obj.location.z = 1.5
__result__ = {'name': obj.name, 'index': INDEX, 'cpu_seconds': cpu, 'checksum': checksum}
'''

SETUP = '''
import sys
from mathutils import Quaternion
assert not sys._is_gil_enabled() and 'bootstrap' in sys.modules
from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
bpy.ops.mesh.primitive_cube_add(size=1, location=(-2,0,0))
bpy.context.object.name = 'Preserved user object'
for area in bpy.context.screen.areas:
    if area.type == 'VIEW_3D':
        space = area.spaces.active
        space.shading.type = 'SOLID'
        space.shading.color_type = 'RANDOM'
        space.overlay.show_floor = False
        space.overlay.show_axis_x = False
        space.overlay.show_axis_y = False
        space.region_3d.view_rotation = Quaternion((0.88,0.34,0.12,0.29)).normalized()
        space.region_3d.view_location = (3,1,1)
        space.region_3d.view_distance = 17
bpy.ops.ed.undo_push(message='Before live parallel source submission')
result = {'gil': sys._is_gil_enabled(), 'sentinel': bpy.context.object.name}
'''

PREFIX = 'from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\n'


def run(qa, out):
    out = Path(out).resolve()
    out.mkdir(exist_ok=False)
    verdict = {'ok': False, 'scope': 'live_gui_parallel_sources', 'steps': qa.log}
    try:
        verdict['startup'] = qa.step('prepare owned GUI scene', qa.eval, SETUP)
        scripts = [{'source': PROGRAM.replace('INDEX', str(i)), 'filename': f'live-gui-{i}.py'} for i in range(10)]
        (out/'input.json').write_text(json.dumps({'scripts': scripts}, indent=2)+'\n')
        handle = qa.step('submit ten live GUI sources', qa.eval, PREFIX+f'''
handle = batch.submit({scripts!r}, timeout_seconds=90)
assert batch.status(handle)['state'] == 'queued'
assert len(bpy.context.scene.objects) == 1
try:
    batch.submit([{{'source': 'pass'}}])
except RuntimeError:
    pass
else:
    raise AssertionError('Second active batch admitted')
result = handle
''')
        poll = PREFIX+f'result = batch.status({handle})'
        qa.wait("len(bpy.context.scene.objects) == 11 or " +
                f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch', fromlist=['status']).status({handle})['state'] in ('failed','discarded','finished')", timeout=30)
        live = qa.step('verify running batch and published objects', qa.eval, poll)
        (out/'initial-status.json').write_text(json.dumps(live, indent=2)+'\n')
        assert live['state'] == 'running', live
        qa.step('capture live shared-scene frame', qa.snap, str(out/'running.png'), area='VIEW_3D')
        after_capture = qa.eval(poll)
        assert after_capture['state'] == 'running', after_capture
        verdict['live_frame'] = {'objects': 11, 'running_before_and_after_capture': True}
        qa.wait(f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch', fromlist=['status']).status({handle})['state'] not in ('queued','running','starting')", timeout=110)
        final = qa.step('read completed receipt', qa.eval, poll)
        (out/'receipt.json').write_text(json.dumps(final, indent=2)+'\n')
        assert final['state'] == 'finished', final
        receipt = final['receipt']
        assert receipt['ok'] and not receipt['gil_enabled'], receipt
        rows = receipt['tasks']
        assert len(rows) == 10 and len({r['native_thread_id'] for r in rows}) == 10
        ratio = sum(r['result']['cpu_seconds'] for r in rows)/receipt['worker_wall_seconds']
        assert ratio > 1.5, ratio
        names = [r['result']['name'] for r in rows]
        check = f'''
names = {names!r}
assert len(bpy.context.scene.objects) == 11
assert tuple(bpy.data.objects['Preserved user object'].location) == (-2,0,0)
for i,name in enumerate(names):
    obj = bpy.data.objects[name]
    assert tuple(obj.location) == (i%5*2,i//5*2,1.5)
    assert tuple(obj.scale) == (1,1,1+i/8)
    assert len(obj.data.vertices) == 8
result = {{'objects': 11, 'worker_objects': 10, 'sentinel_preserved': True}}
'''
        verdict['final'] = qa.step('verify completed geometry and original object', qa.eval, check)
        qa.step('capture completed scene', qa.snap, str(out/'finished.png'), area='VIEW_3D')
        qa.step('undo batch through native keymap', qa.cmd, 'sequence', steps=[
            {'focus_area': 'VIEW_3D'}, {'press': {'key': 'Z', 'ctrl': True}}])
        qa.eval("assert len(bpy.context.scene.objects) == 1; assert bpy.data.objects.get('Preserved user object')")
        qa.step('redo batch through native keymap', qa.cmd, 'sequence', steps=[
            {'focus_area': 'VIEW_3D'}, {'press': {'key': 'Z', 'ctrl': True, 'shift': True}}])
        qa.eval(check)
        path = out/'live-parallel-scene.blend'
        qa.step('save live result', qa.eval, f'bpy.ops.wm.save_as_mainfile(filepath={str(path)!r})')
        qa.step('reopen live result', qa.eval, f'bpy.ops.wm.open_mainfile(filepath={str(path)!r}, use_scripts=False, load_ui=False)')
        qa.eval(check)
        qa.step('capture reopened scene', qa.snap, str(out/'reopened.png'), area='VIEW_3D')
        verdict.update(cpu_over_wall=ratio, native_worker_threads=10,
                       names=names, project=str(path), visual_review_required=True)
        verdict['controls'] = run_controls(qa, handle)
        verdict['ok'] = True
        return verdict
    except Exception as exc:
        verdict['error'] = str(exc)
        raise
    finally:
        (out/'verdict.json').write_text(json.dumps(verdict, indent=2)+'\n')


def run_controls(qa, previous):
    checks = qa.step('verify GUI controller boundaries and pending cancellation', qa.eval, PREFIX+f'''
import _bpy, threading
rejected = []
def foreign():
    try:
        _bpy._mixar_task_gui_control('status', {previous})
    except RuntimeError:
        rejected.append(True)
thread = threading.Thread(target=foreign)
thread.start()
thread.join(5)
assert not thread.is_alive() and rejected == [True]
try:
    batch.status(True)
except TypeError:
    pass
else:
    raise AssertionError('Boolean handle admitted')
pending = batch.submit([{{'source': 'raise AssertionError("cancelled request ran")'}}])
batch.cancel(pending)
assert batch.status(pending)['state'] == 'cancelled'
try:
    batch.status({previous})
except ReferenceError:
    pass
else:
    raise AssertionError('Old handle did not become stale')
assert len(bpy.context.scene.objects) == 11
result = {{'foreign_rejected': True, 'pending_cancelled': True, 'old_handle_stale': True}}
''')
    failed = qa.eval(PREFIX+"result = batch.submit([{'source': 'raise ValueError(\"expected-live-worker-error\")'}])")
    expression = "__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch', fromlist=['status']).status"
    qa.wait(f"{expression}({failed})['state'] in ('finished','failed')", timeout=15)
    result = qa.eval(PREFIX+f'result = batch.status({failed})')
    assert result['state'] == 'finished' and not result['receipt']['ok'], result
    assert result['receipt']['tasks'][0]['error']['type'] == 'ValueError', result
    active = qa.eval(PREFIX+"result = batch.submit([{'source': 'while True:\\n    value = 1'}], timeout_seconds=30)")
    qa.wait(f"{expression}({active})['state'] == 'running'", timeout=10)
    qa.eval(PREFIX+f'batch.cancel({active})')
    qa.wait(f"{expression}({active})['state'] in ('finished','failed')", timeout=15)
    result = qa.eval(PREFIX+f'result = batch.status({active})')
    assert result['state'] == 'finished' and not result['receipt']['ok'], result
    assert result['receipt']['tasks'][0]['error']['type'] == 'InterruptedError', result
    qa.eval('assert len(bpy.context.scene.objects) == 11')
    return checks | {'worker_error_attributed': True, 'running_cancel_drained': True}
