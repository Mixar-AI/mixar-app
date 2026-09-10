# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Same admitted programs through GUI control and real JSON-RPC dispatch."""
import importlib.util
import json
from pathlib import Path
import time

STATE='_mixar_cancel_transport'
PREFIX=f"import sys,json,threading\nstate=sys.modules[{STATE!r}]\n"


def run(qa,out,mode,transport):
    spec=importlib.util.spec_from_file_location('_cancel_programs',Path(__file__).with_name('parallel_cancellation_cases.py'))
    cases=importlib.util.module_from_spec(spec);spec.loader.exec_module(cases)
    qa.eval(f"import sys\nassert sys._is_gil_enabled() == {mode=='gil'}")
    qa.eval(f"""
import sys,types
from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch
from mixar.modules.space_mixie_chat.core.parallel_rpc import create_parallel_rpc
from mixar.modules.space_mixie_chat.core.jsonrpc_client import JSONRPCWebSocketClient
from mixar.modules.space_mixie_chat.core.session import SessionManager
from mixar.modules.space_mixie_chat.constants import SessionState
from mixar.modules.space_mixie_chat.core.connection_manager import get_connection_manager
# The fixture owns a local real RPC client. Disable the unrelated outbound
# WebSocket auto-connect, whose post-load startup resets fake session state.
manager=get_connection_manager();manager.disconnect();manager.connect=lambda: False
state=types.ModuleType({STATE!r});state.batch=batch;state.handles={{}}
state.bridge=create_parallel_rpc();assert state.bridge is not None
state.client=JSONRPCWebSocketClient('http://127.0.0.1','qa-local-only',parallel_rpc=state.bridge)
sys.modules[{STATE!r}]=state
bpy.context.scene.mixie_session_id='qa-cancellation'
SessionManager.set_state(bpy.context.scene,SessionState.BUSY)
for obj in list(bpy.data.objects): bpy.data.objects.remove(obj,do_unlink=True)
""")
    rid=0
    def rpc(operation,params):
        nonlocal rid
        rid+=1
        message={'jsonrpc':'2.0','id':rid,'method':'blender.parallel.'+operation,'params':params}
        qa.eval(PREFIX+f"thread=threading.Thread(target=state.client._handle_message,args=({message!r},))\nthread.start()\nthread.join(5)\nassert not thread.is_alive()")
        qa.wait(f"not __import__('sys').modules[{STATE!r}].client._outbound.empty()",timeout=5)
        reply=qa.eval(PREFIX+"result=json.loads(state.client._outbound.get_nowait())")
        assert reply['id']==rid
        return reply['result']
    description=rpc('describe',{});epoch=description['epoch']
    def action(operation,key,scripts=None,seconds=30):
        if transport=='rpc':
            params={'epoch':epoch,'batch_key':key}
            if operation=='submit':params.update(scripts=scripts,timeout_seconds=seconds,scene_session_id='qa-cancellation')
            reply=rpc(operation,params);assert reply['success'],reply
            return reply
        if operation=='submit':
            return qa.eval(PREFIX+f"state.handles[{key!r}]=state.batch.submit({scripts!r},timeout_seconds={seconds},retain=True)\nresult=state.handles[{key!r}]")
        return qa.eval(PREFIX+f"result=state.batch.{operation}(state.handles[{key!r}])")
    def terminal(key,limit=6):
        started=time.monotonic()
        while time.monotonic()-started<limit:
            value=action('status',key)
            if value['state'] not in ('queued','starting','running'):return value
            time.sleep(.01)
        raise AssertionError('Bounded GUI join failed; watchdog termination is failure')
    proof={'mode':mode,'transport':transport,'rejections':{},'runs':[],
           'rpc_scope':'real local JSON-RPC dispatcher; unrelated outbound WebSocket disabled'}
    for name,source in cases.UNSUPPORTED.items():
        action('submit',name,[{'source':"import bpy\nbpy.ops.mesh.primitive_cube_add()"},
                              {'source':source,'filename':name+'.py'}])
        value=terminal(name)
        (out/(name+'-admission.json')).write_text(json.dumps(value,indent=2))
        assert value['state']=='failed' and value['receipt']['error']['code']=='unsupported_cancellation_control',value
        assert value['receipt']['error']['filename']==name+'.py'
        assert not value['receipt'].get('tasks')
        qa.eval('assert len(bpy.data.objects)==0')
        action('release',name)
        proof['rejections'][name]=value['receipt']['error']
    for stop in ('cancel','deadline'):
        qa.eval('for obj in list(bpy.data.objects): bpy.data.objects.remove(obj,do_unlink=True)')
        scripts=[]
        for i,(name,source) in enumerate(cases.BOUNDED.items()):
            marker=f"bpy.ops.mesh.primitive_cube_add(size=1,location=({i*2},0,0))"
            scripts.append({'filename':name+'.py','source':'import bpy\n'+source.replace('START',marker)})
        started=time.monotonic();key='bounded-'+stop
        action('submit',key,scripts,seconds=3 if stop=='deadline' else 30)
        qa.wait('len(bpy.data.objects)==3',timeout=5)
        assert action('status',key)['state']=='running'
        time.sleep(.03)
        requested=time.monotonic()
        if stop=='cancel':action('cancel',key)
        value=terminal(key);joined=time.monotonic()
        (out/(key+'.json')).write_text(json.dumps(value,indent=2))
        receipt=value['receipt'];assert not receipt['ok'] and receipt['undo_recorded']
        assert receipt['gil_enabled']==(mode=='gil')
        cleanup={}
        for row in receipt['tasks']:
            name=row['filename'].removesuffix('.py')
            assert row['error']['type']==('InterruptedError' if stop=='cancel' else 'TimeoutError'),row
            assert row['execution_started'] and row['python_execution_events']>0
            assert row['result'] is None and row['publication_error'] is None
            cleanup[name]=cases.stopped_cleanup(name,row['stdout'])
        assert joined-requested<5
        action('release',key)
        qa.eval('assert len(bpy.data.objects)==3')
        qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True}}])
        qa.eval('assert len(bpy.data.objects)==0')
        qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True,'shift':True}}])
        qa.eval('assert len(bpy.data.objects)==3')
        qa.eval("from mixar.modules.space_mixie_chat.core.session import SessionManager\nfrom mixar.modules.space_mixie_chat.constants import SessionState\nSessionManager.set_state(bpy.context.scene,SessionState.IDLE)")
        project=out/(key+'.blend')
        qa.eval(f'bpy.ops.wm.save_as_mainfile(filepath={str(project)!r})')
        qa.eval(f'bpy.ops.wm.open_mainfile(filepath={str(project)!r},load_ui=False,use_scripts=False)')
        qa.eval('assert len(bpy.data.objects)==3')
        qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'HOME'}}])
        qa.snap(str(out/(key+'.png')),area='VIEW_3D')

        # A new admitted batch proves both native ownership and retained receipt
        # cleanup; this is not just a terminal status assertion.
        if transport=='rpc':
            qa.eval("from mixar.modules.space_mixie_chat.core.session import SessionManager\nfrom mixar.modules.space_mixie_chat.constants import SessionState\nbpy.context.scene.mixie_session_id='qa-cancellation'\nSessionManager.set_state(bpy.context.scene,SessionState.BUSY)")
        next_key='after-'+stop
        action('submit',next_key,cases.normal_scripts())
        subsequent=terminal(next_key)
        assert subsequent['receipt']['ok'],subsequent
        assert len(subsequent['receipt']['tasks'])==len(cases.BOUNDED)
        for row in subsequent['receipt']['tasks']:
            assert row['result']==42
            assert row['stdout'].splitlines()==cases.CLEANUP[row['filename'].removesuffix('.py')]
        action('release',next_key)
        proof['runs'].append({'stop':stop,'join_seconds_from_request':joined-requested,
            'total_seconds':joined-started,'deadline_seconds':3 if stop=='deadline' else None,
            'ownership_released':True,'subsequent_batch_success':True,'cleanup_verified':True,
            'undo_redo':True,'saved_reopened':True,'normal_cleanup_verified':True,'cleanup':cleanup})
    # A fresh pending batch is cancelled immediately before the harness sends
    # quit. The fixture verifies actual process exit without a forced kill.
    qa.eval('for obj in list(bpy.data.objects): bpy.data.objects.remove(obj,do_unlink=True)')
    source="import bpy\ntry:\n    bpy.ops.mesh.primitive_cube_add()\n    while True:\n        value=1\nfinally:\n    print('quit-cleanup')"
    action('submit','cancel-quit',[{'source':source}],seconds=300)
    qa.wait('len(bpy.data.objects)==1',timeout=5)
    assert action('status','cancel-quit')['state']=='running'
    action('cancel','cancel-quit')
    proof['cancel_followed_by_quit']=True
    return proof
