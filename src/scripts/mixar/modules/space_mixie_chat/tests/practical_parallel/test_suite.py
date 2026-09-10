# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runner contract checks; real scene correctness is checked by host.py in Blender."""
import importlib.util
import json
from pathlib import Path
import pytest

HERE=Path(__file__).resolve().parent
from .workloads import CASES, PROFILES, scripts
from .run import summarize, invoke
from .report import render_report
from . import run


def test_all_workloads_compile_and_pass_current_worker_admission():
    core=HERE.parents[1]/'core'/'parallel_source_policy.py'
    spec=importlib.util.spec_from_file_location('practical_policy',core)
    policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
    for profile in PROFILES:
        for case in CASES:
            records=scripts(case,10,profile)
            assert len(records)==10
            policy.prepare_batch(records,capabilities=False)
            for r in records:
                assert 'thread_time' not in r['source'] and 'sleep' not in r['source']


def row(tmp_path,mode,objects,ok=True):
    p=tmp_path/(mode+'.json');p.write_text(json.dumps({'objects':objects}))
    return dict(case='terrain',mode=mode,ok=ok,warmup=False,repetition=0,
                script_seconds=2 if mode=='gil' else 1,process_seconds=3,verification=str(p),
                comparison={'contract':run.TIMING_CONTRACT,'workers':2,'manifest_sha256':'same',
                            'fixture_sha256':'same','executable_sha256':'same'},gil_enabled=mode=='gil')


def matching_rows(tmp_path):
    return [row(tmp_path,mode,{'A':1}) for mode in ('gil','nogil','main')]


def test_scene_mismatch_never_earns_speedup(tmp_path):
    rows=matching_rows(tmp_path)
    rows[1]=row(tmp_path,'nogil',{'A':2})
    result=summarize(rows,['terrain'],1)[0]
    assert not result['ok'] and 'worker_speedup' not in result


def test_missing_repeat_never_passes(tmp_path):
    rows=matching_rows(tmp_path)
    assert not summarize(rows,['terrain'],2)[0]['ok']


def test_matching_work_earns_measured_ratio_and_excludes_warmup(tmp_path):
    rows=matching_rows(tmp_path)
    rows.append(dict(rows[0],warmup=True,script_seconds=100))
    result=summarize(rows,['terrain'],1)[0]
    assert result['ok'] and result['worker_speedup']==2


def test_failed_run_without_verification_cannot_crash_summary(tmp_path):
    rows=matching_rows(tmp_path)
    rows[1]=dict(case='terrain',mode='nogil',ok=False,warmup=False,repetition=0)
    result=summarize(rows,['terrain'],1)[0]
    assert not result['ok'] and 'worker_speedup' not in result


@pytest.mark.parametrize('field',['contract','workers','manifest_sha256','fixture_sha256','executable_sha256'])
def test_mismatched_execution_contract_cannot_earn_speedup(tmp_path,field):
    rows=matching_rows(tmp_path)
    rows[1]['comparison'][field]='different'
    result=summarize(rows,['terrain'],1)[0]
    assert not result['ok'] and 'worker_speedup' not in result and 'process_speedup' not in result


def test_main_startup_advantage_cannot_inflate_matched_ratio(tmp_path):
    rows=matching_rows(tmp_path)
    rows[2].update(script_seconds=100,process_seconds=100)
    result=summarize(rows,['terrain'],1)[0]
    assert result['worker_speedup']==2 and result['process_speedup']==1


@pytest.mark.parametrize('bad_time',[0,-1,float('nan'),float('inf')])
def test_invalid_measurement_never_earns_speedup(tmp_path,bad_time):
    rows=matching_rows(tmp_path);rows[1]['script_seconds']=bad_time
    result=summarize(rows,['terrain'],1)[0]
    assert not result['ok'] and 'worker_speedup' not in result


def test_duplicate_repetition_cannot_replace_missing_mode(tmp_path):
    rows=matching_rows(tmp_path);rows[1]=dict(rows[0])
    assert not summarize(rows,['terrain'],1)[0]['ok']


def test_unexpected_gil_state_cannot_earn_speedup(tmp_path):
    rows=matching_rows(tmp_path);rows[1]['gil_enabled']=True
    assert not summarize(rows,['terrain'],1)[0]['ok']


def test_both_modes_use_identical_launcher_except_gil_and_output(tmp_path,monkeypatch):
    app=tmp_path/'app';app.write_text('same executable')
    manifest=tmp_path/'input.json';manifest.write_text('{}')
    fixture=tmp_path/'input.blend';fixture.write_text('same scene')
    config=dict(case='terrain',jobs=2,manifest=str(manifest),fixture=str(fixture))
    commands=[]
    def fake_invoke(app,args,folder,label,timeout):
        commands.append(args)
        output=Path(args[-1]);output.mkdir()
        receipt=dict(gil_enabled=args[-3]=='gil',startup_scripts_skipped=True,
                     undo_recorded=True,main_selection_preserved=True,worker_wall_seconds=1,
                     tasks=[dict(status='success',native_thread_id=i) for i in range(2)])
        (output/'result.json').write_text(json.dumps(receipt))
        return 2
    def fake_verify(app,action,current,folder,timeout):
        assert action=='verify'
        Path(current['verification']).write_text(json.dumps(dict(ok=True,objects={},version='test')))
    monkeypatch.setattr(run,'invoke',fake_invoke);monkeypatch.setattr(run,'host',fake_verify)
    rows=[run.one_run(app,mode,config,tmp_path/mode,60,False) for mode in run.MATCHED_MODES]
    assert all(r['ok'] for r in rows)
    assert rows[0]['comparison']==rows[1]['comparison']
    assert commands[0][:-3]==commands[1][:-3]
    assert commands[0][-3:-1]==['gil',str(manifest)]
    assert commands[1][-3:-1]==['nogil',str(manifest)]


def test_legacy_report_cannot_display_old_process_speedup(tmp_path):
    report=dict(prepared_only=False,ok=True,config=dict(profile='smoke',repeats=1),rows=[],
                summaries=[dict(case='terrain',ok=True,modes={},performance_case=True,process_speedup=99)])
    path=tmp_path/'report.html';render_report(report,path)
    assert '99.000' not in path.read_text() and 'speedup ratios suppressed' in path.read_text()


def test_report_escapes_errors(tmp_path):
    report=dict(prepared_only=False,ok=False,error='<script>alert(1)</script>',
                config=dict(profile='smoke',repeats=1),summaries=[],rows=[])
    path=tmp_path/'report.html';render_report(report,path)
    assert '<script>' not in path.read_text() and '&lt;script&gt;' in path.read_text()


def test_timeout_stops_only_owned_process(tmp_path,monkeypatch):
    import subprocess
    import pytest
    calls=[]
    class Process:
        def wait(self,timeout=None):
            calls.append(('wait',timeout))
            if timeout is not None: raise subprocess.TimeoutExpired('owned-app',timeout)
        def kill(self): calls.append(('kill',))
    monkeypatch.setattr(run.subprocess,'Popen',lambda *a,**k:Process())
    with pytest.raises(RuntimeError,match='timed out'):
        invoke(Path('/owned-app'),[],tmp_path,'test',1)
    assert calls==[('wait',1),('kill',),('wait',None)]


def test_interrupt_stops_owned_process(tmp_path,monkeypatch):
    import pytest
    calls=[]
    class Process:
        def wait(self,timeout=None):
            if timeout is not None: raise KeyboardInterrupt
            calls.append('reaped')
        def kill(self): calls.append('killed')
    monkeypatch.setattr(run.subprocess,'Popen',lambda *a,**k:Process())
    with pytest.raises(KeyboardInterrupt):
        invoke(Path('/owned-app'),[],tmp_path,'test',1)
    assert calls==['killed','reaped']
