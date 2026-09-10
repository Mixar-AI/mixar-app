# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run from a system Python; all modeling happens in owned background app processes."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time

if __package__:
    from .workloads import CASES, PROFILES, scripts
    from .report import render_report
else:
    from workloads import CASES, PROFILES, scripts
    from report import render_report

HERE=Path(__file__).resolve().parent
BASE=['--background','--factory-startup','--disable-autoexec']
MATCHED_MODES=('gil','nogil')
TIMING_CONTRACT='isolated-source-worker-wall-v2'


def write(path,value):
    Path(path).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n')


def fingerprint(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''): digest.update(block)
    return digest.hexdigest()


def executable(value):
    path=Path(value).expanduser().resolve()
    if path.suffix=='.app':
        options=[path/'Contents/MacOS'/name for name in ('Mixar','Blender','blender')]
        path=next((p for p in options if p.is_file()),path)
    if not path.is_file() or not os.access(path,os.X_OK):
        raise ValueError(f'Not an executable: {path}')
    return path


def invoke(app,args,folder,label,timeout):
    environment=dict(os.environ,MIXAR_USER_RESOURCES=str(folder/'resources'),
                     MIXAR_OPERATION_HISTORY_DIR=str(folder/'history'),
                     BLENDER_USER_CONFIG=str(folder/'resources'/'config'))
    # A caller's Python path/home must not override the embedded runtime.
    environment.pop('PYTHONHOME',None);environment.pop('PYTHONPATH',None)
    environment.pop('MIXAR_PARALLEL_GUI_NO_GIL',None)
    environment.pop('PYTHON_GIL',None)
    command=[str(app),*map(str,args)]
    write(folder/(label+'-command.json'),command)
    start=time.perf_counter()
    with (folder/(label+'.log')).open('w') as log:
        process=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,env=environment)
        try:
            code=process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill();process.wait()
            raise RuntimeError(f'{label} timed out after {timeout}s; inspect {label}.log') from None
        except BaseException:
            # Only this runner's background process is stopped, including Ctrl-C.
            process.kill();process.wait()
            raise
    elapsed=time.perf_counter()-start
    if code: raise RuntimeError(f'{label} exited {code}; inspect {label}.log')
    return elapsed


def host(app,action,config,folder,timeout):
    path=folder/(action+'-config.json');write(path,config)
    return invoke(app,[*BASE,'--python-exit-code','1','--python',config['host_script'],'--',action,path],
                  folder,action,timeout)


def one_run(app,mode,config,folder,timeout,render):
    folder.mkdir()
    matched=mode in MATCHED_MODES
    scene=folder/'batch'/'parallel-scripts.blend' if matched else folder/'scene.blend'
    receipt=folder/'batch'/'result.json' if matched else folder/'receipt.json'
    current=dict(config,scene=str(scene),receipt=str(receipt),verification=str(folder/'verified.json'),
                 render=str(folder/'preview.png') if render else None)
    row=dict(case=config['case'],mode=mode,path=str(folder),ok=False)
    try:
        if matched:
            wall=invoke(app,[*BASE,'--','--mixar-parallel-scripts',mode,config['manifest'],folder/'batch'],
                        folder,'batch',timeout+60)
        else:
            wall=host(app,'sequential',current,folder,timeout+60)
        raw=json.loads(receipt.read_text())
        tasks=raw['tasks']
        assert len(tasks)==config['jobs'],'Wrong completed task count'
        assert all(t['status']=='success' and not t.get('error') and not t.get('publication_error')
                   and not t.get('serialization_error') for t in tasks),'A task failed'
        if matched:
            assert raw.get('gil_enabled') is (mode=='gil'),'Unexpected GIL state'
            assert raw.get('startup_scripts_skipped') is True,'Unexpected startup path'
            assert not raw.get('launch_error') and raw.get('undo_recorded') and not raw.get('undo_error')
            assert raw.get('main_selection_preserved'),'Main selection changed'
            assert len({t['native_thread_id'] for t in tasks})==config['jobs'],'Missing worker threads'
            row['comparison']={'contract':TIMING_CONTRACT,'workers':config['jobs'],
                               'manifest_sha256':fingerprint(config['manifest']),
                               'fixture_sha256':fingerprint(config['fixture']),
                               'executable_sha256':fingerprint(app)}
        host(app,'verify',current,folder,timeout+60)
        checked=json.loads(Path(current['verification']).read_text());assert checked['ok']
        row.update(ok=True,script_seconds=raw['worker_wall_seconds'],process_seconds=wall,
                   gil_enabled=raw.get('gil_enabled'),
                   objects=len(checked['objects']),main_calls=raw.get('main_dispatch_executed'),
                   conflicts=sum(t.get('conflicts',0) for t in tasks),version=checked['version'],
                   native_node_values=raw.get('native_node_values'),scene=str(scene),
                   preview=current['render'],verification=current['verification'])
    except Exception as exc:
        row['error']=f'{type(exc).__name__}: {exc}'
    write(folder/'run.json',row)
    return row


def summarize(rows,cases,repeats):
    summaries=[]
    for case in cases:
        measured=[r for r in rows if r['case']==case and not r['warmup']]
        baseline=[r for r in measured if r['mode']=='main' and r['ok']]
        reference=json.loads(Path(baseline[0]['verification']).read_text())['objects'] if baseline else None
        for row in measured:
            row['equivalent']=bool(row['ok'] and reference is not None and
                json.loads(Path(row['verification']).read_text())['objects']==reference)
        primary=[r for r in measured if r['mode'] in MATCHED_MODES]
        complete=all(sorted(r['repetition'] for r in measured if r['mode']==mode)==list(range(repeats))
                     for mode in (*MATCHED_MODES,'main'))
        contract=primary[0].get('comparison') if primary else None
        matched=bool(contract and contract.get('contract')==TIMING_CONTRACT and
                     all(r.get('comparison')==contract and r.get('gil_enabled') is (r['mode']=='gil')
                         for r in primary))
        valid_times=all(all(type(r.get(k)) in (int,float) and math.isfinite(r[k]) and r[k]>0
                            for k in ('script_seconds','process_seconds')) for r in primary)
        good=(complete and matched and valid_times and
              all(r['ok'] and r['equivalent'] for r in measured if r['mode']!='stock'))
        summary=dict(case=case,ok=good,matched_runtime=matched,modes={},performance_case=case!='shared_mesh')
        for mode in (*MATCHED_MODES,'main','stock'):
            selected=[r for r in measured if r['mode']==mode]
            if not selected: continue
            successful=[r for r in selected if r['ok'] and all(
                type(r.get(k)) in (int,float) and math.isfinite(r[k]) and r[k]>0
                for k in ('script_seconds','process_seconds'))]
            summary['modes'][mode]=dict(runs=len(selected),passed=len(successful),
                equivalent=all(r.get('equivalent') for r in selected),
                script_median=statistics.median(r['script_seconds'] for r in successful) if successful else None,
                process_median=statistics.median(r['process_seconds'] for r in successful) if successful else None,
                script_range=[min(r['script_seconds'] for r in successful),max(r['script_seconds'] for r in successful)] if successful else None)
        if good:
            control,parallel=summary['modes']['gil'],summary['modes']['nogil']
            summary['worker_speedup']=control['script_median']/parallel['script_median']
            summary['process_speedup']=control['process_median']/parallel['process_median']
        summaries.append(summary)
    return summaries


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mixar',required=True,help='Experimental executable or .app')
    parser.add_argument('--stock',help='Optional ordinary Blender executable or .app')
    parser.add_argument('--out',required=True,help='New output directory; never overwritten')
    parser.add_argument('--profile',choices=PROFILES,default='standard')
    parser.add_argument('--cases',nargs='+',choices=CASES,default=list(CASES))
    parser.add_argument('--jobs',type=int,default=10)
    parser.add_argument('--repeats',type=int,default=3)
    parser.add_argument('--warmups',type=int,default=1)
    parser.add_argument('--timeout',type=int,default=300)
    parser.add_argument('--render',action='store_true',help='Render first measured scene per mode, outside timings')
    parser.add_argument('--prepare-only',action='store_true',help='Generate workloads without launching apps')
    args=parser.parse_args(argv)
    if not 1<=args.jobs<=10 or args.repeats<1 or args.warmups<0 or not 1<=args.timeout<=300:
        parser.error('jobs: 1..10; repeats: >=1; warmups: >=0; timeout: 1..300')
    if len(set(args.cases))!=len(args.cases): parser.error('Duplicate cases')
    mixar=executable(args.mixar);stock=executable(args.stock) if args.stock else None
    out=Path(args.out).expanduser().resolve();out.mkdir(parents=True,exist_ok=False)
    frozen=out/'suite-source';frozen.mkdir()
    sources={}
    for path in HERE.glob('*.py'):
        data=path.read_bytes();(frozen/path.name).write_bytes(data)
        sources[path.name]=hashlib.sha256(data).hexdigest()
    hashes={str(p):fingerprint(p) for p in {mixar,stock} if p}
    report=dict(schema_version=2,timing_contract=TIMING_CONTRACT,config=vars(args),platform=platform.platform(),cpu_count=os.cpu_count(),executables=hashes,sources=sources,
                rows=[],summaries=[],ok=False,prepared_only=args.prepare_only)
    write(out/'report.json',report)
    try:
        for case in args.cases:
            directory=out/case;directory.mkdir()
            base=dict(case=case,jobs=args.jobs,parameters=PROFILES[args.profile],host_script=str(frozen/'host.py'))
            configs={}
            for engine,app in [('mixar',mixar)]+([('stock',stock)] if stock else []):
                folder=directory/engine;folder.mkdir()
                config=dict(base,fixture=str(folder/'input.blend'),manifest=str(folder/'manifest.json'))
                records=scripts(case,args.jobs,args.profile)
                write(config['manifest'],dict(blend_file=config['fixture'],timeout_seconds=args.timeout,scripts=records))
                source_dir=folder/'scripts';source_dir.mkdir()
                for r in records: (source_dir/r['filename']).write_text(r['source'])
                configs[engine]=config
                if not args.prepare_only: host(app,'fixture',config,folder,args.timeout)
            if args.prepare_only: continue
            for repetition in range(-args.warmups,args.repeats):
                order=[*MATCHED_MODES,'main']+(['stock'] if stock else [])
                shift=(repetition+args.warmups)%len(order);order=order[shift:]+order[:shift]
                for mode in order:
                    engine='stock' if mode=='stock' else 'mixar'
                    folder=directory/engine/f'{mode}-{repetition}'
                    row=one_run(stock if mode=='stock' else mixar,mode,configs[engine],folder,
                                args.timeout,args.render and repetition==0)
                    row.update(repetition=repetition,warmup=repetition<0)
                    report['rows'].append(row)
                    print(case,mode,repetition,'PASS' if row['ok'] else 'FAIL',row.get('error',''),flush=True)
                    write(out/'report.json',report)
        report['summaries']=summarize(report['rows'],args.cases,args.repeats) if not args.prepare_only else []
        report['binaries_unchanged']=all(fingerprint(Path(p))==h for p,h in hashes.items())
        if not report['binaries_unchanged']:
            report['error']='An executable changed during the run; timing comparisons are invalid.'
            for summary in report['summaries']:
                summary['ok']=False
                summary.pop('worker_speedup',None);summary.pop('process_speedup',None)
        report['ok']=bool(report['summaries']) and all(s['ok'] for s in report['summaries']) and report['binaries_unchanged'] and all(r['ok'] for r in report['rows'])
    except Exception as exc:
        report['error']=f'{type(exc).__name__}: {exc}'
    finally:
        write(out/'report.json',report);render_report(report,out/'report.html')
    print(out/'report.html')
    return 0 if report['ok'] or (args.prepare_only and 'error' not in report) else 1


if __name__=='__main__': sys.exit(main())
