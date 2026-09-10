# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
import importlib.util
import os
from pathlib import Path
import pytest
from . import gui_soak
from .support import write


def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
    return value


def test_repeated_gui_batches_native_undo_and_cancel_recovery(tmp_path,monkeypatch):
    bundle=os.environ.get('MIXAR_TEST_PARALLEL_GUI_APP')
    harness=os.environ.get('MIXAR_TEST_QA_HARNESS')
    port=os.environ.get('MIXAR_TEST_QA_PORT')
    if not all((bundle,harness,port)) or os.environ.get('MIXAR_PARALLEL_GUI_NO_GIL')!='1':
        pytest.skip('Requires explicitly owned experimental no-GIL GUI and QA harness')
    harness=Path(harness);port=int(port)
    monkeypatch.syspath_prepend(str(harness/'driver'))
    monkeypatch.syspath_prepend(str(harness/'scenarios'))
    lifecycle=module('_acceptance_lifecycle',harness/'driver/qa_app.py')
    client=module('_acceptance_client',harness/'scenarios/lib.py')
    monkeypatch.setenv('BUILD',bundle)
    owned=[]
    original=lifecycle.subprocess.Popen
    def launch(*args,**kwargs):
        child=original(*args,**kwargs);owned.append(child)
        return child
    with monkeypatch.context() as launch_scope:
        launch_scope.setattr(lifecycle.subprocess,'Popen',launch)
        record=lifecycle.start(port,authoring=True)
    process=owned[0]
    assert process.pid==record['pid']
    write(tmp_path/'ownership.json',record)
    try:
        class BoundedQA(client.QA):
            def cmd(self,command,_sock_timeout=None,**args):
                return super().cmd(command,_sock_timeout=_sock_timeout or
                    float(args.get('timeout',30))+5,**args)
        qa=BoundedQA(port)
        qa.wait("any(a.type=='VIEW_3D' for a in drv.main_window().screen.areas)",timeout=45)
        gui_soak.run(qa,tmp_path/'gui',record['pid'])
    finally:
        (tmp_path/'app.log').write_text((Path(record['out'])/'app.log').read_text(errors='replace'))
        write(tmp_path/'stopped.json',lifecycle.stop(port))
        process.wait(timeout=15)
        write(tmp_path/'process-exit.json',{'pid':process.pid,'returncode':process.returncode})
        assert process.returncode==0,'Owned GUI process did not exit cleanly'
