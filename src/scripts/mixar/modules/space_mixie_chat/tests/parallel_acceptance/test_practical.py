# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Practical terrain, product, city, material and linked-mesh workflows."""
import json
import os
import sys
from .support import HERE, owned_run


def test_practical_workflows_match_gil_control_and_main_reference(real_app):
    output=real_app.folder/'practical'
    command=[sys.executable,str(HERE.parent/'practical_parallel/run.py'),
        '--mixar',str(real_app.binary),'--out',str(output),
        '--profile',os.environ.get('MIXAR_ACCEPTANCE_PRACTICAL_PROFILE','smoke'),
        '--jobs','10','--repeats',os.environ.get('MIXAR_ACCEPTANCE_REPEATS','1'),
        '--warmups',os.environ.get('MIXAR_ACCEPTANCE_WARMUPS','0')]
    owned_run(command,real_app.folder/'practical-runner',env=real_app.environment,
              timeout=1800,interrupt_grace=30)
    report=json.loads((output/'report.json').read_text())
    assert report['schema_version']==2 and report['ok'] and report['binaries_unchanged']
    assert len(report['summaries'])==5
    assert all(s['ok'] and s['matched_runtime'] for s in report['summaries'])
    assert all(row['ok'] for row in report['rows'])
