# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test the evidence gate against false passes and broken process supervision."""
import importlib.util
import json
import os
import subprocess
import sys
import pytest
from . import run
from .scaling import programs
from .support import App, HERE, owned_run
from .workloads import contention


@pytest.mark.parametrize('cases,code,expected',[
    ([],0,'incomplete'),([{'status':'skipped'}],0,'incomplete'),
    ([{'status':'passed'},{'status':'skipped'}],0,'incomplete'),
    ([{'status':'passed'}],1,'failed'),([{'status':'failed'}],0,'failed'),
    ([{'status':'error'}],0,'failed'),([{'status':'passed'}],0,'passed')])
def test_false_pass_gate(cases,code,expected):
    assert run.verdict(cases,code)==expected


def test_junit_preserves_failure_skip_and_collection_errors(tmp_path):
    path=tmp_path/'results.xml'
    path.write_text('''<testsuites><testsuite><testcase name="ok" time="1"/>
    <testcase name="skip"><skipped message="requires Blender"/></testcase>
    <testcase name="failure"><failure message="geometry differs"/></testcase>
    <testcase name="collection"><error message="import failed"/></testcase>
    </testsuite></testsuites>''')
    rows=run.junit(path)
    assert [r['status'] for r in rows]==['passed','skipped','failed','error']
    assert rows[2]['detail']=='geometry differs'


def test_watchdog_is_failure_and_reaps_its_child(tmp_path):
    out=tmp_path/'watchdog'
    with pytest.raises(subprocess.TimeoutExpired):
        owned_run([sys.executable,'-c','import time; time.sleep(30)'],out,timeout=0.25)
    receipt=json.loads((out/'process.json').read_text())
    assert receipt['watchdog_killed'] and receipt['returncode']!=0
    if os.name!='nt':
        with pytest.raises(ProcessLookupError):os.kill(receipt['pid'],0)


def test_failed_process_keeps_evidence_and_will_not_overwrite(tmp_path):
    out=tmp_path/'failed'
    with pytest.raises(AssertionError):
        owned_run([sys.executable,'-c','print("evidence"); raise SystemExit(7)'],out)
    assert (out/'process.log').read_text().strip()=='evidence'
    with pytest.raises(FileExistsError):owned_run([sys.executable,'-c','pass'],out)
    assert json.loads((out/'process.json').read_text())['returncode']==7


def test_source_snapshot_retains_exact_pre_run_bytes(tmp_path,monkeypatch):
    monkeypatch.setattr(run,'ROOT',tmp_path)
    source=tmp_path/'probe.py';source.write_bytes(b'print("original")\n')
    hashes=run.snapshot_sources({source},tmp_path/'evidence')
    source.write_bytes(b'print("changed")\n')
    copy=tmp_path/'evidence/source/probe.py'
    assert copy.read_bytes()==b'print("original")\n'
    assert run.digest(copy)==hashes['probe.py'] and run.digest(source)!=hashes['probe.py']


@pytest.mark.parametrize('kind',['python','batch'])
def test_reused_case_names_cannot_overwrite_original_inputs(tmp_path,monkeypatch,kind):
    app=App(sys.executable,tmp_path)
    monkeypatch.setattr(app,'run',lambda *args,**kwargs: {})
    invoke=(lambda source:app.python('probe',source)) if kind=='python' else (
        lambda source:app.batch('probe',[{'source':source}]))
    path=tmp_path/('probe.py' if kind=='python' else 'probe-input.json')
    invoke('original');original=path.read_bytes()
    with pytest.raises(FileExistsError):invoke('replacement')
    assert path.read_bytes()==original


@pytest.mark.parametrize('workers',[1,4,64])
def test_generated_workloads_are_admitted_and_distribute_exact_fixed_work(workers):
    spec=importlib.util.spec_from_file_location('_acceptance_policy',HERE.parent.parent/'core/parallel_source_policy.py')
    policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
    records,expected=contention(workers,101,128)
    assert (records,expected)==contention(workers,101,128)
    for record in [*records,*programs(workers)]:
        policy.validate_source(record['source'],record.get('filename','generated.py'))
    assignments=[]
    # Execute only with a recording stand-in for build_tile, never bpy stubs.
    for record in programs(workers):
        import ast
        tree=ast.parse(record['source'])
        tree.body=[node for node in tree.body if not isinstance(node,(ast.Import,ast.ImportFrom,ast.FunctionDef))]
        scope={'build_tile':lambda index,obj:assignments.append(index) or index,
               **{name:object() for name in record['objects']}}
        exec(compile(tree,'partition.py','exec'),scope)
    assert sorted(assignments)==list(range(64))
