# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wrappers kept across the removal of their data-block: no backend, no credits.

Replays mixar-backend#2205 (macOS 4.5.2 crash in ``Object_matrix_world_get`` <-
``RNA_property_float_get_array`` <- ``mathutils_rna_matrix_get`` <-
``mathutils_matrix_translation_get`` <- ``Vector_richcmpr``). A script kept a
view of an object's ``matrix_world``, the object was freed (``remove()`` through
another reference, a file reload), and comparing the kept value read freed
memory. Freeing an ID only invalidated its one cached struct wrapper; property
and array wrappers, the wrapper behind every ``mathutils`` view, wrappers of
structs inside the ID and bound functions kept their pointers. The
``MIXAR-2205`` overlays clear all of them when the ID is freed, so each access
raises ReferenceError; the ``valid`` case (live wrappers, removing a DIFFERENT
data-block) must be unchanged.

In the app, by the QA harness (``run(qa)``): every case is an agent-style
script sent through the real in-app executor; ``undo`` goes through a direct
exec. The same app process (pid) must answer after every case.

Headless, one case per process, which is what shows the crash on an unfixed
build (``MallocScribble=1`` makes freed memory unreadable at once)::

    MallocScribble=1 Mixar.app/Contents/MacOS/Mixar -b --factory-startup \\
        --python tests/qa/stale_id_wrapper_e2e.py -- <case>

prints ``QA2205 <case> <json>`` and exits 0 when every probe matched, 3 when
one did not; a crash is the process dying on a signal. ``-- list`` prints the
case names.

Replay: QA_HARNESS=../mixar-qa-harness MIXAR_QA_PORT=<port>
QA_SCENARIO_OUT=<dir> python3 tests/qa/stale_id_wrapper_e2e.py
"""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stale_id_wrapper_cases import CASES, PRELUDE  # noqa: E402

SCENARIO = 'stale_id_wrapper'
# No undo stack without a window.
HEADLESS_SKIP = ('undo',)


def _diff(got, want):
    return {k: (got.get(k), v) for k, v in {**want, 'leftover': 0}.items() if got.get(k) != v}


def _headless(argv):
    """`Mixar -b --python <this file> -- <case>`: one case in this process."""
    names = [name for name, _code, _want in CASES if name not in HEADLESS_SKIP]
    if not argv or argv[0] == 'list':
        print('QA2205 cases ' + ' '.join(names), flush=True)
        return 0
    name = argv[0]
    code, want = next((c, w) for n, c, w in CASES if n == name)
    print('QA2205 start ' + name, flush=True)
    namespace = {}
    exec(compile(PRELUDE + code, '<QA2205 %s>' % name, 'exec'), namespace)
    got = namespace['__RESULT__']
    diff = _diff(got, want)
    print('QA2205 %s %s' % (name, json.dumps({'ok': not diff, 'got': got, 'diff': diff},
                                             default=str, sort_keys=True)), flush=True)
    return 3 if diff else 0


if 'bpy' in sys.modules and __name__ == '__main__':
    _argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    # os._exit: the verdict is printed; skip an exit path that the unfixed
    # build's stale wrappers could still crash in.
    sys.stdout.flush()
    os._exit(_headless(_argv))

_HARNESS = os.environ.get('QA_HARNESS') or str(Path(__file__).resolve().parents[3] / 'mixar-qa-harness')
sys.path.insert(0, str(Path(_HARNESS) / 'scenarios'))
from lib import ScenarioFail, run_scenario  # noqa: E402

PROCESS = '''
import os
assert os.environ.get('MIXAR_QA') == '1'
result = {'pid': os.getpid(), 'version': bpy.app.version_string,
          'build_hash': bpy.app.build_hash.decode()}
'''

# One agent script through the real executor.
EXECUTOR = '''
from mixar.modules.space_mixie_chat.core.executor import get_executor
r = get_executor().execute({code!r}, push_undo=False)
result = {{'success': bool(r.success), 'error': r.error, 'value': r.return_value}}
'''
DIRECT = '''
ns = {{}}
exec(compile({code!r}, '<QA2205>', 'exec'), ns)
result = ns['__RESULT__']
'''
# Cases an agent script cannot run as written; sent with a direct exec.
DIRECT_ONLY = ('undo',)


def _write_evidence(evidence):
    out = os.environ.get('QA_SCENARIO_OUT')
    if not out:
        return
    path = Path(out)
    path.mkdir(parents=True, exist_ok=True)
    (path / f'{SCENARIO}.json').write_text(json.dumps(evidence, indent=2, default=str) + '\n')


def _run_case(qa, name, code):
    if name in DIRECT_ONLY:
        return 'direct', qa.eval(DIRECT.format(code=PRELUDE + code))
    reply = qa.eval(EXECUTOR.format(code=PRELUDE + code))
    if not reply['success']:
        return 'executor', {'error': reply['error']}
    return 'executor', reply['value']


def _run(qa, evidence):
    qa.step('dismiss_splash', qa.dismiss_splash)
    before = evidence['before'] = qa.step('process_before', qa.eval, PROCESS)
    mismatches = []
    for name, code, want in CASES:
        via, got = qa.step(name, _run_case, qa, name, code)
        pid = qa.eval(PROCESS)['pid']
        evidence['cases'][name] = {'via': via, 'pid': pid, **got}
        diff = _diff(got, want)
        if 'error' in got:
            diff['error'] = (got['error'], None)
        if pid != before['pid']:
            diff['pid'] = (pid, before['pid'])
        if diff:
            mismatches.append(f'{name}: {diff}')
    after = evidence['after'] = qa.step('process_after', qa.eval, PROCESS)
    if after['pid'] != before['pid']:
        raise ScenarioFail(f"app restarted: pid {before['pid']} -> {after['pid']}")
    if mismatches:
        raise ScenarioFail('stale data-block wrappers (got, want): ' + '; '.join(mismatches))
    return {'pid': before['pid'], 'build_hash': before['build_hash'], 'cases': evidence['cases']}


def run(qa):
    evidence = {'scenario': SCENARIO, 'ok': False, 'cases': {}}
    try:
        verdict = _run(qa, evidence)
        evidence['ok'] = True
        return verdict
    except Exception as exc:
        evidence['failure'] = str(exc)
        raise
    finally:
        _write_evidence(evidence)


if __name__ == '__main__':
    run_scenario(SCENARIO, run)
