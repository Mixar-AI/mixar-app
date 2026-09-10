# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real JSON-RPC dispatch threads into the native shared-scene GUI executor.

The test client never connects to a server; responses are read from its real
outbound JSON queue. This proves client transport dispatch, not backend tooling.
"""
import importlib.util
import json
from pathlib import Path
import time

_spec = importlib.util.spec_from_file_location('_rpc_live_fixture', Path(__file__).with_name('parallel_gui_live_scenario.py'))
_live = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_live)
STATE = '_mixar_parallel_rpc_qa'
PREFIX = f"import sys, json, threading\nstate = sys.modules[{STATE!r}]\n"


def run(qa, out):
    out = Path(out).resolve()
    out.mkdir(exist_ok=False)
    verdict = {'ok': False, 'steps': qa.log, 'scope': 'gui_jsonrpc_dispatch_and_native_workers'}
    request_index = 0

    def rpc(operation, params):
        nonlocal request_index
        rid = request_index
        request_index += 1
        message = {'jsonrpc': '2.0', 'id': rid, 'method': 'blender.parallel.'+operation, 'params': params}
        qa.eval(PREFIX+f'''
thread = threading.Thread(target=state.client._handle_message, args=({message!r},))
thread.start()
thread.join(5)
assert not thread.is_alive()
''')
        qa.wait(f"not __import__('sys').modules[{STATE!r}].client._outbound.empty()", timeout=15)
        response = qa.eval(PREFIX+"result = json.loads(state.client._outbound.get_nowait())")
        assert response['id'] == rid, response
        return response['result']

    def finish(key, epoch, timeout=110):
        deadline = time.monotonic()+timeout
        while time.monotonic() < deadline:
            value = rpc('status', {'epoch': epoch, 'batch_key': key})
            assert value['success'], value
            if value['state'] not in ('queued', 'running', 'starting'):
                return value
            time.sleep(0.1)
        raise AssertionError('RPC batch did not become terminal')

    try:
        qa.step('prepare owned scene and real RPC client', qa.eval, _live.SETUP+f'''
import types, sys
from mixar.modules.space_mixie_chat.core.parallel_rpc import create_parallel_rpc
from mixar.modules.space_mixie_chat.core.jsonrpc_client import JSONRPCWebSocketClient
from mixar.modules.space_mixie_chat.core.session import SessionManager
from mixar.modules.space_mixie_chat.constants import SessionState
bpy.context.scene.mixie_session_id = 'qa-parallel-rpc-session'
SessionManager.set_state(bpy.context.scene, SessionState.BUSY)
state = types.ModuleType({STATE!r})
state.bridge = create_parallel_rpc()
assert state.bridge is not None
state.client = JSONRPCWebSocketClient('http://127.0.0.1', 'qa-local-only', parallel_rpc=state.bridge)
sys.modules[{STATE!r}] = state
''')
        description = rpc('describe', {})
        assert description['success'] and description['capability'] == 'parallel_bpy_v1'
        epoch = description['epoch']
        scripts = [{'source': _live.PROGRAM.replace('INDEX', str(i)), 'filename': f'rpc-{i}.py'} for i in range(10)]
        params = {'epoch': epoch, 'batch_key': 'ten-objects', 'scene_session_id': description['scene_session_id'], 'scripts': scripts, 'timeout_seconds': 90}
        (out/'input.json').write_text(json.dumps(params, indent=2)+'\n')
        accepted = qa.step('submit explicit ten-script RPC batch', rpc, 'submit', params)
        assert accepted['success'], accepted
        duplicate = qa.step('replay lost acknowledgement without resubmitting', rpc, 'submit', params)
        assert duplicate == accepted
        conflict = rpc('submit', dict(params, timeout_seconds=89))
        assert conflict['error']['code'] == 'batch_key_conflict', conflict
        stale = rpc('submit', dict(params, epoch='old-connection'))
        assert not stale['success'], stale
        qa.wait('len(bpy.context.scene.objects) == 11', timeout=35)
        value = rpc('status', {'epoch': epoch, 'batch_key': 'ten-objects'})
        assert value['state'] == 'running', value
        qa.step('capture live RPC-authored objects', qa.snap, str(out/'running.png'), area='VIEW_3D')
        assert rpc('status', {'epoch': epoch, 'batch_key': 'ten-objects'})['state'] == 'running'
        completed = finish('ten-objects', epoch)
        (out/'receipt.json').write_text(json.dumps(completed, indent=2)+'\n')
        receipt = completed['receipt']
        assert completed['state'] == 'finished' and receipt['ok'], completed
        rows = receipt['tasks']
        assert len(rows) == 10 and len({row['native_thread_id'] for row in rows}) == 10
        ratio = sum(row['result']['cpu_seconds'] for row in rows)/receipt['worker_wall_seconds']
        assert ratio > 1.5, ratio
        names = [row['result']['name'] for row in rows]
        check = f'''
assert len(bpy.context.scene.objects) == 11
assert tuple(bpy.data.objects['Preserved user object'].location) == (-2,0,0)
for i,name in enumerate({names!r}):
    obj = bpy.data.objects[name]
    assert tuple(obj.location) == (i%5*2,i//5*2,1.5)
    assert tuple(obj.scale) == (1,1,1+i/8) and len(obj.data.vertices) == 8
'''
        qa.eval(check)
        qa.step('capture completed RPC scene', qa.snap, str(out/'finished.png'), area='VIEW_3D')
        qa.cmd('sequence', steps=[{'focus_area': 'VIEW_3D'}, {'press': {'key': 'Z', 'ctrl': True}}])
        qa.eval('assert len(bpy.context.scene.objects) == 1')
        qa.cmd('sequence', steps=[{'focus_area': 'VIEW_3D'}, {'press': {'key': 'Z', 'ctrl': True, 'shift': True}}])
        qa.eval(check)
        path = out/'rpc-parallel-scene.blend'
        qa.eval(f'bpy.ops.wm.save_as_mainfile(filepath={str(path)!r})')
        qa.eval(f'bpy.ops.wm.open_mainfile(filepath={str(path)!r}, use_scripts=False, load_ui=False)')
        qa.eval(check)
        qa.step('capture reopened RPC scene', qa.snap, str(out/'reopened.png'), area='VIEW_3D')
        local = qa.eval("from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\nresult = batch.submit([{'source': '__result__ = 42'}])")
        qa.wait(f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch', fromlist=['status']).status({local})['state'] == 'finished'", timeout=15)
        assert rpc('status', {'epoch': epoch, 'batch_key': 'ten-objects'})['receipt'] == receipt
        assert rpc('release', {'epoch': epoch, 'batch_key': 'ten-objects'})['released']
        assert rpc('release', {'epoch': epoch, 'batch_key': 'ten-objects'})['released']
        assert rpc('submit', params)['error']['code'] == 'batch_released'
        qa.eval("from mixar.modules.space_mixie_chat.core.session import SessionManager\nfrom mixar.modules.space_mixie_chat.constants import SessionState\nbpy.context.scene.mixie_session_id = 'qa-parallel-rpc-session'\nSessionManager.set_state(bpy.context.scene, SessionState.BUSY)")
        cancelled = dict(params, batch_key='cancelled', scripts=[{'source': 'while True:\n    value = 1'}])
        assert rpc('submit', cancelled)['success']
        qa.wait(f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch', fromlist=['status']).status(__import__('sys').modules[{STATE!r}].bridge._batches['cancelled']['handle'])['state'] == 'running'", timeout=15)
        assert not rpc('release', {'epoch': epoch, 'batch_key': 'cancelled'})['success']
        assert rpc('cancel', {'epoch': epoch, 'batch_key': 'cancelled'})['success']
        cancel_result = finish('cancelled', epoch, timeout=15)
        assert cancel_result['state'] in ('cancelled', 'finished'), cancel_result
        assert rpc('release', {'epoch': epoch, 'batch_key': 'cancelled'})['released']
        qa.eval(check)

        # Enqueue and switch scenes within the SAME Main callback: workers
        # cannot start until the outer native window boundary afterwards.
        switched = qa.step('reject a queued batch after foreground scene switch', qa.eval, '''
from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch
original_name = bpy.context.scene.name
other = bpy.data.scenes.new('RPC unrelated scene')
handle = batch.submit([{'source': 'import bpy; bpy.ops.mesh.primitive_cube_add()'}], retain=True)
drv.main_window().scene = other
result = {'handle': handle, 'original': original_name, 'other': other.name,
          'context_scene': bpy.context.scene.name, 'window_scene': drv.main_window().scene.name}
''')
        (out/'scene-switch-submission.json').write_text(json.dumps(switched, indent=2)+'\n')
        qa.wait(f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch', fromlist=['status']).status({switched['handle']})['state'] not in ('queued', 'starting', 'running')", timeout=45)
        refusal = qa.eval(f"from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\nresult = batch.status({switched['handle']})")
        (out/'scene-switch-result.json').write_text(json.dumps(refusal, indent=2)+'\n')
        assert refusal['state'] == 'failed' and 'different scene' in refusal['error'] and refusal['receipt'] is None, refusal
        qa.eval(f"assert len(bpy.data.scenes[{switched['other']!r}].objects) == 0\nassert len(bpy.data.scenes[{switched['original']!r}].objects) == 11\ndrv.main_window().scene = bpy.data.scenes[{switched['original']!r}]\nbpy.data.scenes.remove(bpy.data.scenes[{switched['other']!r}])\nfrom mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\nbatch.release({switched['handle']})")

        # Eight native receipts can be held; the ninth is cancelled while still
        # queued, so rejection must never execute its primitive creation.
        retained = []
        for index in range(8):
            handle = qa.eval("from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\nresult = batch.submit([{'source': '__result__ = 42'}], retain=True)")
            qa.wait(f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch', fromlist=['status']).status({handle})['state'] == 'finished'", timeout=15)
            retained.append(handle)
        qa.eval('''
from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch
try:
    batch.submit([{'source': 'import bpy; bpy.ops.mesh.primitive_cube_add()'}], retain=True)
except RuntimeError:
    pass
else:
    raise AssertionError('Retention overflow was accepted')
''')
        qa.eval(check)
        qa.eval(f"from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\nfor handle in {retained!r}:\n    assert batch.status(handle)['receipt']['ok']\n    batch.release(handle)")

        disconnected = dict(cancelled, batch_key='disconnect-running')
        assert rpc('submit', disconnected)['success']
        qa.wait(f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch', fromlist=['status']).status(__import__('sys').modules[{STATE!r}].bridge._batches['disconnect-running']['handle'])['state'] == 'running'", timeout=15)
        qa.step('disconnect drains running workers before dropping their receipt', qa.eval, PREFIX+"thread = threading.Thread(target=state.client.disconnect)\nthread.start()\nthread.join(5)\nassert not thread.is_alive()")
        qa.wait(f"__import__('sys').modules[{STATE!r}].bridge._batches['disconnect-running']['released']", timeout=15)
        qa.eval(check)
        verdict.update(ok=True, cpu_over_wall=ratio, workers=10, duplicate_submission_replayed=True,
                       retained_receipt_survived=True, release_idempotent=True,
                       cancellation=True, disconnect_drained=True, scene_switch_refused=refusal,
                       retention_capacity=8, project=str(path), names=names)
        return verdict
    except Exception as exc:
        verdict['error'] = str(exc)
        raise
    finally:
        try:
            qa.eval(PREFIX+f"state.client.disconnect()\nsys.modules.pop({STATE!r}, None)")
        except Exception:
            pass
        (out/'verdict.json').write_text(json.dumps(verdict, indent=2)+'\n')
