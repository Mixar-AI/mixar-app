# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
import json
import math
import os
import statistics
from .scaling import fixture, oracle, programs
from .support import successful, write


def test_fixed_work_scaling_and_exact_scene_parity(real_app):
    counts = [int(x) for x in os.environ.get('MIXAR_ACCEPTANCE_WORKERS', '1,4,16').split(',')]
    assert counts[0] == 1, 'Scaling requires a one-worker control'
    units, grid = 64, int(os.environ.get('MIXAR_ACCEPTANCE_GRID', '24'))
    repeats = int(os.environ.get('MIXAR_ACCEPTANCE_REPEATS', '1'))
    warmups = int(os.environ.get('MIXAR_ACCEPTANCE_WARMUPS', '0'))
    assert repeats>=1 and warmups>=0 and grid>=2
    report = {'scope':'fixed_work_one_process_nogil_scaling','units':units,'grid':grid,
              'worker_counts':counts,'repeats':repeats,'warmups':warmups,'rows':[], 'ok':False,
              'performance_claim_allowed':False,'binary_sha256':real_app.sha256,
              'precreated_empty_objects':units, 'controlled_idle_hardware_verified':False}
    path = real_app.folder/'scaling.json'
    write(path, report)
    reference = None
    try:
        scene_fixture=real_app.folder/'input.blend'
        real_app.python('fixture',fixture(units)+f'\nbpy.ops.wm.save_as_mainfile(filepath={str(scene_fixture)!r})')
        for repetition in range(-warmups,repeats):
            shift=(repetition+warmups)%len(counts)
            order=counts[shift:]+counts[:shift]
            for workers in order:
                name=f'workers-{workers}-repeat-{repetition}'
                process,receipt,output=real_app.batch(name,programs(workers,units,grid),
                    fixture=scene_fixture,deadline=120,timeout=180)
                successful(receipt,workers,'nogil')
                assert all(type(v) in (int,float) and math.isfinite(v) and v>0
                    for v in (receipt['worker_wall_seconds'],process['seconds']))
                assert sorted(i for t in receipt['tasks'] for i in t['result'])==list(range(units))
                snapshot=real_app.folder/(name+'-geometry.json')
                real_app.python(name+'-verify',oracle(output/'parallel-scripts.blend',snapshot,units,grid))
                actual=json.loads(snapshot.read_text())
                if reference is None:
                    assert workers==1
                    reference=actual
                assert actual==reference,'Geometry differs from one-worker control'
                report['rows'].append({'workers':workers,'repeat':repetition,
                    'worker_seconds':receipt['worker_wall_seconds'],'process_seconds':process['seconds'],
                    'main_calls':receipt['main_dispatch_executed'],
                    'conflicts':sum(t['conflicts'] for t in receipt['tasks']),
                    'snapshot':str(snapshot),'scene':str(output/'parallel-scripts.blend')})
                write(path,report)
        samples={n:[r for r in report['rows'] if r['workers']==n and r['repeat']>=0] for n in counts}
        baseline=statistics.median(r['worker_seconds'] for r in samples[1])
        report['summary']=[{'workers':n,
            'worker_median':statistics.median(r['worker_seconds'] for r in rows),
            'worker_range':[min(r['worker_seconds'] for r in rows),max(r['worker_seconds'] for r in rows)],
            'speedup_vs_one':baseline/statistics.median(r['worker_seconds'] for r in rows),
            'efficiency':baseline/statistics.median(r['worker_seconds'] for r in rows)/n}
            for n,rows in samples.items()]
        report.update(ok=True,repeated_measurement_protocol_complete=repeats>=3 and warmups>=1,
                      performance_caveat='Only on controlled idle hardware; no speedup threshold is a correctness gate')
    finally:
        write(path,report)
