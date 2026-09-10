# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""One explicit, fail-closed entry point for shared-scene parallel acceptance."""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import platform
import socket
import sys
import xml.etree.ElementTree as ET

if __package__:
    from .support import HERE, digest, executable, owned_run, write
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from support import HERE, digest, executable, owned_run, write

TESTS=HERE.parent
ROOT=HERE.parents[6]
GROUPS={
    'harness':[HERE/'test_runner.py',HERE/'test_visual.py',TESTS/'practical_parallel/test_suite.py'],
    'policy':[TESTS/'test_parallel_source_policy.py', TESTS/'test_parallel_cancellation_policy.py',
              TESTS/'test_parallel_build_variant.py'],
    'native':[TESTS/'test_parallel_native_access.py'],
    'python-native':[TESTS/'test_parallel_native_dispatch.py', TESTS/'test_parallel_native_weakref.py'],
    'transport':[TESTS/'test_parallel_rpc.py', ROOT/'tests/test_parallel_rpc_transport.py',
                 TESTS/'test_parallel_main_callbacks.py'],
    'app':[TESTS/name for name in (
        'test_parallel_isolated_app.py','test_parallel_external_app.py',
        'test_parallel_existing_app.py','test_parallel_copy_app.py','test_parallel_vertex_app.py',
        'test_parallel_material_app.py','test_parallel_node_app.py','test_parallel_node_iteration_app.py',
        'test_parallel_node_values_app.py','test_parallel_shader_types_app.py',
        'test_parallel_native_links_app.py')],
    'stress':[HERE/'test_stress.py'],
    'cancellation':[HERE/'test_cancellation.py'],
    'soak':[HERE/'test_gui_soak.py'],
    'gui':[TESTS/name for name in (
        'test_parallel_gui_app.py','test_parallel_gui_live_app.py','test_parallel_rpc_gui_app.py',
        'test_parallel_material_gui_app.py','test_parallel_node_gui_app.py',
        'test_parallel_node_values_gui_app.py','test_parallel_shader_types_gui_app.py',
        'test_parallel_native_links_gui_app.py','test_parallel_rna_constructor_app.py',
        'test_parallel_cancellation_gui_app.py')],
    'practical':[HERE/'test_practical.py'],
    'scaling':[HERE/'test_scaling.py'],
    'sanitizers':[HERE/'test_sanitizers.py'],
}
GAPS=[
    'No finite suite proves all scripts, schedules or native data races safe.',
    'Full-app ASan/UBSan/TSan coverage is separate from component instrumentation.',
    'General transaction semantics, arbitrary native-call preemption, all modifiers/modes and platform parity remain outside these guarantees.',
    'GUI screenshots require independent visual inspection; a numeric pass is not pixel approval.',
]


def junit(path):
    root=ET.parse(path).getroot()
    cases=list(root.iter('testcase'))
    rows=[]
    for case in cases:
        state='passed'
        detail=''
        for kind in ('skipped','failure','error'):
            node=case.find(kind)
            if node is not None:
                state={'failure':'failed','error':'error','skipped':'skipped'}[kind]
                detail=node.get('message','')
        rows.append({'name':case.get('classname','')+'::'+case.get('name',''),
                     'status':state,'seconds':float(case.get('time','0')),'detail':detail})
    return rows


def verdict(cases, returncode):
    if returncode!=0 or any(c['status'] in ('failed','error') for c in cases):
        return 'failed'
    if not cases or any(c['status']=='skipped' for c in cases):
        return 'incomplete'
    return 'passed'


def runtime_hashes(binary):
    result={str(binary):digest(binary)}
    if binary.parent.name=='MacOS':
        modules=binary.parents[1]/'Resources/5.0/scripts/mixar/modules'
        chat=modules/'space_mixie_chat'
        for path in (chat/'constants.py', *chat.rglob('parallel*.py')):
            if path.exists():result[str(path)]=digest(path)
    return result


def snapshot_sources(paths,out):
    hashes={}
    for path in sorted(paths):
        data=path.read_bytes();relative=path.relative_to(ROOT)
        target=out/'source'/relative;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
        hashes[str(relative)]=hashlib.sha256(data).hexdigest()
    return hashes


def render(report,out):
    lines=['# Parallel Blender acceptance', '', f"Selected checks: **{report['status']}**.",
           '', 'This report does not certify unrestricted parallel Blender.', '',
           '| Group | Status | Passed | Failed/errors | Skipped |',
           '|---|---|---:|---:|---:|']
    for name,row in report['groups'].items():
        cases=row.get('cases',[])
        counts={s:sum(c['status']==s for c in cases) for s in ('passed','failed','error','skipped')}
        lines.append(f"| {name} | {row['status']} | {counts['passed']} | {counts['failed']+counts['error']} | {counts['skipped']} |")
        if row.get('error'):lines.append(f"\n{name}: {row['error']}\n")
    lines.extend(['',f"Runtime unchanged: {report['runtime_unchanged']}. Sources unchanged: {report['source_unchanged']}.",
                  '', '## Untested boundaries','',*('- '+gap for gap in GAPS),
                  '',f"Unselected groups: {', '.join(report['unselected_groups']) or 'none'}.",
                  '', 'Exact cases, commands, logs, process outcomes and hashes are in report.json and each group directory.'])
    (out/'report.md').write_text('\n'.join(lines)+'\n')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',required=True,help='Use a frozen experimental executable or .app')
    parser.add_argument('--out',required=True,help='New evidence directory, never overwritten')
    parser.add_argument('--groups',nargs='+',choices=GROUPS,default=list(GROUPS))
    parser.add_argument('--profile',choices=['quick','full'],default='quick')
    parser.add_argument('--harness',help='mixar-qa-harness checkout, needed for gui')
    parser.add_argument('--free-threaded-python',help='Standalone free-threaded Python with headers; needed for python-native')
    parser.add_argument('--port',type=int,help='Free QA port; selected automatically when omitted')
    parser.add_argument('--group-timeout',type=int,default=1800)
    args=parser.parse_args(argv)
    if len(set(args.groups))!=len(args.groups) or args.group_timeout<30:
        parser.error('Use unique groups and a group timeout of at least 30 seconds')
    binary=executable(args.app)
    out=Path(args.out).expanduser().resolve();out.mkdir(parents=True,exist_ok=False)
    full=args.profile=='full'
    env=dict(os.environ,MIXAR_TEST_PARALLEL_APP=str(binary),
             MIXAR_ACCEPTANCE_WORKERS='1,2,4,8,16,32,64' if full else '1,4,16',
             MIXAR_ACCEPTANCE_SEEDS='7,29,101' if full else '7',
             MIXAR_ACCEPTANCE_STEPS='128' if full else '24',
             MIXAR_ACCEPTANCE_GRID='64' if full else '24',
             MIXAR_ACCEPTANCE_REPEATS='3' if full else '1',
             MIXAR_ACCEPTANCE_WARMUPS='1' if full else '0',
             MIXAR_ACCEPTANCE_SOAK_BATCHES='50' if full else '3',
             MIXAR_ACCEPTANCE_PRACTICAL_PROFILE='standard' if full else 'smoke',
             MIXAR_ACCEPTANCE_SANITIZERS='1')
    for key in ('PYTHONHOME','PYTHONPATH','PYTHON_GIL','MIXAR_TEST_SANITIZER',
                'MIXAR_PARALLEL_GUI_NO_GIL','MIXAR_PARALLEL_GUI_GIL_CONTROL'):
        env.pop(key,None)
    if args.free_threaded_python:
        env['MIXAR_TEST_FREE_THREADED_PYTHON']=str(executable(args.free_threaded_python))
    selected_sources=(set(HERE.glob('*.py')) | set(TESTS.glob('parallel_*.py')) |
        set((TESTS/'practical_parallel').glob('*.py')) |
        set((TESTS.parent/'core').glob('parallel*.py')) |
        {TESTS.parent/'constants.py'} | {p for name in args.groups for p in GROUPS[name]})
    if set(args.groups) & {'native','python-native','sanitizers'}:
        native=ROOT/'src/source/blender'
        selected_sources.update(p for folder in (native/'blenlib',native/'python')
            for p in folder.rglob('*') if p.suffix in ('.cc','.hh','.h') and
            (p.name.startswith(('mixar_','bpy_task','bpy_weakref'))))
    report={'status':'running','profile':args.profile,'groups':{},'platform':platform.platform(),
            'cpu_count':os.cpu_count(),'runtime_before':runtime_hashes(binary),
            'source_hashes':snapshot_sources(selected_sources,out),
            'test_python':sys.version,'test_executable':sys.executable,
            'parameters':{k:v for k,v in env.items() if k.startswith('MIXAR_ACCEPTANCE_')},
            'unselected_groups':sorted(set(GROUPS)-set(args.groups)), 'gaps':GAPS,
            'unrestricted_parallelism_certified':False}
    write(out/'report.json',report)
    try:
        for name in args.groups:
            row={'status':'running'};report['groups'][name]=row
            directory=out/name;directory.mkdir()
            try:
                dependencies={'harness':('PIL',),'transport':('websocket','requests','keyring','httpx','mistune','truststore'),
                              'app':('PIL',),'gui':('PIL',),'soak':('PIL',)}.get(name,())
                missing=[module for module in dependencies if importlib.util.find_spec(module) is None]
                if missing:
                    raise RuntimeError('Missing '+', '.join(missing)+'; install parallel_acceptance/requirements.txt')
                if name=='python-native' and not env.get('MIXAR_TEST_FREE_THREADED_PYTHON'):
                    raise RuntimeError('Provide --free-threaded-python with development headers')
                if name in ('gui','soak'):
                    if not args.harness or not (Path(args.harness)/'driver/qa_app.py').is_file():
                        raise RuntimeError('GUI group requires --harness with driver/qa_app.py')
                    if binary.parent.name!='MacOS':
                        raise RuntimeError('Current GUI launcher requires a macOS .app; other platforms untested')
                    port=args.port
                    if port is None:
                        with socket.socket() as sock:
                            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
                    env.update(MIXAR_TEST_PARALLEL_GUI_APP=str(binary.parents[2]),
                               MIXAR_TEST_QA_HARNESS=str(Path(args.harness).resolve()),
                               MIXAR_TEST_QA_PORT=str(port),MIXAR_PARALLEL_GUI_NO_GIL='1')
                xml=directory/'junit.xml'
                command=[sys.executable,'-m','pytest','-q','--tb=short','--import-mode=prepend',
                         *map(str,GROUPS[name]),f'--junitxml={xml}',f'--basetemp={directory/"cases"}']
                process=owned_run(command,directory/'runner',env=env,
                                  timeout=args.group_timeout,expected=(0,1,2,3,4,5),interrupt_grace=45)
                row['cases']=junit(xml) if xml.exists() else []
                row['status']=verdict(row['cases'],process['returncode'])
                row['seconds']=process['seconds']
                if name in ('gui','soak'):row['visual_review']='required'
            except Exception as error:
                row.update(status='failed',error=f'{type(error).__name__}: {error}')
            print(name,row['status'],flush=True)
            write(out/'report.json',report)
    finally:
        report['changed_sources']=[p for p,value in report['source_hashes'].items()
            if not (ROOT/p).is_file() or digest(ROOT/p)!=value]
        report['source_unchanged']=not report['changed_sources']
        report['runtime_after']=runtime_hashes(binary)
        report['runtime_unchanged']=report['runtime_before']==report['runtime_after']
        report['status']='passed' if (len(report['groups'])==len(args.groups) and
            all(r['status']=='passed' for r in report['groups'].values()) and
            report['runtime_unchanged'] and report['source_unchanged']) else 'failed_or_incomplete'
        write(out/'report.json',report);render(report,out)
    print(out/'report.md')
    return 0 if report['status']=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
