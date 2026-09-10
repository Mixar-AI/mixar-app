# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Repeated edits/undo/redo/cancel/recovery in one owned GUI process."""
import os
from pathlib import Path
import statistics
import subprocess
import time
from .support import write
from .visual import capture
from .workloads import contention, setup, verify_contention

PREFIX = 'from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\n'
STATUS = "__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status"


def finish(qa, handle, timeout=90):
    qa.wait(f"{STATUS}({handle})['state'] not in ('queued','starting','running')", timeout=timeout)
    return qa.eval(PREFIX+f'result = batch.status({handle})')


def rss(pid):
    return int(subprocess.check_output(['ps','-o','rss=','-p',str(pid)],text=True).strip())*1024


def run(qa, out, pid):
    out = Path(out); out.mkdir(exist_ok=False)
    workers, steps = 4, 256
    batches = int(os.environ.get('MIXAR_ACCEPTANCE_SOAK_BATCHES','3'))
    assert batches >= 2
    report = {'ok':False, 'batches':[], 'pid':pid, 'visual_review_required':True,
              'scope':'same_process_native_undo_redo_cancellation_recovery'}
    path = out/'soak.json'
    try:
        qa.eval(setup(workers)+f'''
import sys
from mathutils import Quaternion
assert not sys._is_gil_enabled()
bpy.context.preferences.edit.undo_steps = 16
for i in range({workers}):
    bpy.data.objects['Local'+str(i)].location = (i*2,0,({steps}-1)/128)
bpy.data.materials['SharedMaterial'].diffuse_color = (0,0,0,0)
for area in bpy.context.screen.areas:
    if area.type == 'VIEW_3D':
        area.spaces.active.shading.type = 'SOLID'
        area.spaces.active.shading.color_type = 'RANDOM'
        area.spaces.active.region_3d.view_rotation = Quaternion((0.88,0.34,0.12,0.29)).normalized()
        area.spaces.active.region_3d.view_location = (3,0,0)
        area.spaces.active.region_3d.view_distance = 14
bpy.ops.ed.undo_push(message='Acceptance soak baseline')
''')
        capture(qa,out/'baseline.png')
        cumulative = [0.0]*workers
        baseline_rss = None
        for iteration in range(batches):
            records, delta = contention(workers, 101+iteration, steps)
            write(out/f'input-{iteration}.json',records)
            qa.eval('''
import time
state = {'last':time.monotonic(), 'gaps':[], 'enabled':True}
def acceptance_heartbeat(state=state, now=time.monotonic):
    current = now()
    state['gaps'].append(current-state['last'])
    state['last'] = current
    return 0.02 if state['enabled'] else None
bpy.app.driver_namespace['_acceptance_heartbeat'] = state
bpy.app.timers.register(acceptance_heartbeat, first_interval=0.02)
''')
            handle = qa.eval(PREFIX+f'result=batch.submit({records!r},timeout_seconds=60)')
            final = finish(qa,handle)
            write(out/f'receipt-{iteration}.json',final)
            assert final['state']=='finished' and final['receipt']['ok'],final
            assert not final['receipt']['gil_enabled']
            tasks = final['receipt']['tasks']
            assert len(tasks)==workers and len({t['native_thread_id'] for t in tasks})==workers
            assert [t['result'] for t in tasks]==[{'identity':i,'steps':steps} for i in range(workers)]
            heartbeat = qa.eval("s=bpy.app.driver_namespace['_acceptance_heartbeat']; s['enabled']=False; result=s['gaps']")
            assert heartbeat,'Main-loop heartbeat never ran during the batch'
            previous = cumulative[:]
            cumulative = [a+b for a,b in zip(cumulative,delta)]
            check = verify_contention(workers,cumulative,steps)
            qa.eval(check)
            qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True}}])
            qa.eval(verify_contention(workers,previous,steps))
            qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True,'shift':True}}])
            qa.eval(check)
            memory = rss(pid)
            # First iteration includes lazy initialization and establishes the baseline.
            if baseline_rss is None: baseline_rss = memory
            report['batches'].append({'index':iteration,'handle':handle,'rss_bytes':memory,
                'heartbeat_gaps_seconds':heartbeat,'heartbeat_max_seconds':max(heartbeat),
                'worker_seconds':final['receipt']['worker_wall_seconds']})
            write(path,report)
            assert max(heartbeat) < float(os.environ.get('MIXAR_ACCEPTANCE_MAIN_GAP_LIMIT','5'))
            assert memory-baseline_rss < int(os.environ.get('MIXAR_ACCEPTANCE_RSS_GROWTH_MB','256'))*1024**2
        capture(qa,out/'finished.png')
        pending = qa.eval(PREFIX+"h=batch.submit([{'source':'raise AssertionError(\"pending cancellation executed\")'}]); batch.cancel(h); result=batch.status(h)")
        assert pending['state']=='cancelled',pending
        active = qa.eval(PREFIX+"result=batch.submit([{'source':'while True:\\n    value=1'}],timeout_seconds=30)")
        qa.wait(f"{STATUS}({active})['state']=='running'",timeout=10)
        started = time.monotonic()
        qa.eval(PREFIX+f'batch.cancel({active})')
        cancelled = finish(qa,active,timeout=10)
        report['cancel_seconds']=time.monotonic()-started
        write(out/'cancelled.json',cancelled)
        assert cancelled['state']=='finished' and not cancelled['receipt']['ok'],cancelled
        assert cancelled['receipt']['tasks'][0]['error']['type']=='InterruptedError'
        recovered = qa.eval(PREFIX+"result=batch.submit([{'source':'__result__=\"recovered\"'}])")
        result = finish(qa,recovered)
        assert result['receipt']['ok'] and result['receipt']['tasks'][0]['result']=='recovered'
        qa.eval(check)
        scene = out/'soak.blend'
        qa.eval(f'bpy.ops.wm.save_as_mainfile(filepath={str(scene)!r})')
        qa.eval(f'bpy.ops.wm.open_mainfile(filepath={str(scene)!r},use_scripts=False,load_ui=False)')
        qa.eval(check)
        capture(qa,out/'reopened.png')
        gaps = sorted(g for row in report['batches'] for g in row['heartbeat_gaps_seconds'])
        report.update(ok=True,scene=str(scene),pending_cancelled=True,running_cancelled=True,
                      subsequent_batch_success=True,heartbeat_median_seconds=statistics.median(gaps),
                      heartbeat_p99_seconds=gaps[min(len(gaps)-1,int(len(gaps)*0.99))])
    finally:
        write(path,report)
