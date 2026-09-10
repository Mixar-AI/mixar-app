# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Owned GUI/RPC cancellation; watchdog termination is always a test failure."""
import importlib.util
import json
import os
from pathlib import Path
import threading
import time
import pytest


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('mode',['gil','nogil'])
@pytest.mark.parametrize('transport',['gui','rpc'])
def test_bounded_cancellation_through_live_controller(tmp_path,monkeypatch,mode,transport):
    bundle=os.environ.get('MIXAR_TEST_PARALLEL_GUI_APP')
    harness=os.environ.get('MIXAR_TEST_QA_HARNESS')
    port=os.environ.get('MIXAR_TEST_QA_PORT')
    if not all((bundle,harness,port)):
        pytest.skip('Requires separate experimental QA app and reserved port')
    harness=Path(harness);port=int(port)
    monkeypatch.syspath_prepend(str(harness/'driver'))
    monkeypatch.syspath_prepend(str(harness/'scenarios'))
    monkeypatch.setenv('BUILD',str(Path(bundle).resolve()))
    monkeypatch.setenv('MIXAR_PARALLEL_GUI_NO_GIL','1')
    monkeypatch.setenv('MIXAR_PARALLEL_GUI_GIL_CONTROL','1' if mode=='gil' else '0')
    life=load('_cancel_life',harness/'driver/qa_app.py')
    lib=load('_cancel_client',harness/'scenarios/lib.py')
    scenario=load('_cancel_scenario',Path(__file__).with_name('parallel_cancellation_gui_scenario.py'))
    original=life.subprocess.Popen
    owned=[];watchdogs=[];terminated=[]
    def launch(*args,**kwargs):
        proc=original(*args,**kwargs);owned.append(proc)
        def expire():
            if proc.poll() is None:
                terminated.append(proc.pid)
                (tmp_path/'WATCHDOG_FAILED.json').write_text(json.dumps({'pid':proc.pid,'reason':'120 second app watchdog'}))
                proc.kill();proc.wait(timeout=10)
        timer=threading.Timer(120,expire);timer.daemon=True;timer.start();watchdogs.append(timer)
        return proc
    monkeypatch.setattr(life.subprocess,'Popen',launch)
    record=None
    try:
        record=life.start(port,authoring=True)
        (tmp_path/'ownership.json').write_text(json.dumps(record,indent=2))
        proc=owned[0];assert proc.pid==record['pid']
        qa=lib.QA(port)
        qa.wait("any(a.type=='VIEW_3D' for a in drv.main_window().screen.areas)",timeout=45)
        qa.wait("hasattr(bpy.context.scene,'mixie_session_id')",timeout=45)
        proof=scenario.run(qa,tmp_path,mode,transport)
        # Cancel followed immediately by quit; native lifecycle must drain,
        # and the actual owned process must exit (closed socket is insufficient).
        started=time.monotonic()
        stopped=life.stop(port)
        proc.wait(timeout=10)
        proof['quit_seconds']=time.monotonic()-started
        proof['exit_code']=proc.returncode
        assert proof['quit_seconds']<10 and proc.returncode==0 and not terminated
        (tmp_path/'stopped.json').write_text(json.dumps(stopped,indent=2))
        (tmp_path/'verdict.json').write_text(json.dumps(proof,indent=2))
    finally:
        if record:
            (tmp_path/'app.log').write_text((Path(record['out'])/'app.log').read_text(errors='replace'))
        for proc in owned:
            if proc.poll() is None:
                try:
                    if record: life.stop(port)
                    proc.wait(timeout=10)
                except Exception:
                    terminated.append(proc.pid)
                    (tmp_path/'WATCHDOG_FAILED.json').write_text(json.dumps({'pid':proc.pid,'reason':'owned cleanup failed'}))
                    proc.kill();proc.wait(timeout=10)
        for timer in watchdogs: timer.cancel()
        (tmp_path/'cleanup.json').write_text(json.dumps({'watchdog_terminated':terminated,
            'owned_processes':[{'pid':proc.pid,'exit_code':proc.returncode} for proc in owned]},indent=2))
    assert not terminated,'Watchdog termination is failed cancellation'
