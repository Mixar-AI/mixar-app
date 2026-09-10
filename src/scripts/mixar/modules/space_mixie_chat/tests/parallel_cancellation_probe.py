# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixed diagnostic: actual SourceBatch admission, cancel, finish and ownership."""
import importlib.util
import json
from pathlib import Path
import queue
import time
import _bpy


def run(core, output):
    spec=importlib.util.spec_from_file_location('_cancel_cases', Path(__file__).with_name('parallel_cancellation_cases.py'))
    cases=importlib.util.module_from_spec(spec);spec.loader.exec_module(cases)
    output=output/'cancellation';output.mkdir()
    proof={'rejections':{},'runs':[]}
    def manifest(name, scripts, seconds=10):
        path=output/(name+'.json')
        path.write_text(json.dumps({'scripts':scripts,'timeout_seconds':seconds}))
        return path
    def free_host():
        token=_bpy._mixar_task_source_control('open')
        _bpy._mixar_task_source_control('close',token)
    for name, source in cases.UNSUPPORTED.items():
        path=manifest(name,[{'source':"print('must-not-launch')"}, {'source':source,'filename':name+'.py'}])
        try: core.SourceBatch(path,output/name)
        except ValueError as error:
            detail=core._error_info(error)
            assert detail['code']=='unsupported_cancellation_control' and detail['filename']==name+'.py'
            proof['rejections'][name]=detail
        else: raise AssertionError('Unsafe cancellation program launched')
        assert not (output/name).exists()
        free_host()
    original=core._prepare
    marks=queue.Queue()
    def prepare(*args):
        info,records,scene,seconds=original(*args)
        for record in records: record['builtins']['mark_started']=marks.put
        return info,records,scene,seconds
    core._prepare=prepare
    try:
        for stop in ('cancel','deadline'):
            scripts=[{'filename':name+'.py','source':source.replace('START', 'mark_started('+repr(name)+')')}
                     for name,source in cases.BOUNDED.items()]
            name='bounded-'+stop
            started=time.monotonic()
            batch=core.SourceBatch(manifest(name,scripts,2 if stop=='deadline' else 30),output/name)
            seen=set()
            while len(seen)!=len(scripts):
                assert not batch.poll()
                while not marks.empty(): seen.add(marks.get_nowait())
                assert time.monotonic()-started<5
                time.sleep(.001)
            # Each marker executes within its protected body. Give nested
            # Python frames time to reach the repeated loop before stopping.
            time.sleep(.02)
            requested=time.monotonic()
            if stop=='cancel': batch.cancel()
            while not batch.poll():
                assert time.monotonic()-started<6, 'Watchdog boundary: worker join failed'
                time.sleep(.001)
            try: batch.finish()
            except RuntimeError as error: assert 'attributed errors' in str(error)
            else: raise AssertionError('Stopped task reported success')
            # finish owns the actual join, publication, persistence and release.
            # READY alone does not establish a bounded lifecycle completion.
            joined=time.monotonic()
            assert joined-started<6, 'Watchdog boundary: lifecycle finish failed'
            receipt=json.loads((output/name/'result.json').read_text())
            assert batch._done and receipt['undo_recorded']
            cleanup={}
            for row in receipt['tasks']:
                key=row['filename'].removesuffix('.py')
                assert row['execution_started'] and row['python_execution_events']>0
                assert row['error']['type']==('InterruptedError' if stop=='cancel' else 'TimeoutError'),row
                assert row['result'] is None and row['publication_error'] is None
                cleanup[key]=cases.stopped_cleanup(key,row['stdout'])
            free_host()
            proof['runs'].append({'stop':stop,'join_seconds_from_request':joined-requested,
                'total_seconds':joined-started,'deadline_seconds':2 if stop=='deadline' else None,
                'ownership_released':True,'cleanup_verified':True,'cleanup':cleanup})
    finally: core._prepare=original
    next_batch=core.SourceBatch(manifest('after-cancel',cases.normal_scripts()),output/'after-cancel')
    normal=next_batch.wait()['tasks']
    assert len(normal)==len(cases.BOUNDED)
    for row in normal:
        assert row['result']==42
        assert row['stdout'].splitlines()==cases.CLEANUP[row['filename'].removesuffix('.py')]
    proof['normal_cleanup_verified']=True
    proof['subsequent_batch_success']=True
    (output/'proof.json').write_text(json.dumps(proof,indent=2))
    print('MIXAR_CANCELLATION_ADMISSION_PROBE_PASSED')
    return proof
