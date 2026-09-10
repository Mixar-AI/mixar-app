# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Black-box admission-or-termination contract; never weakens a known hanging case."""
import pytest

ESCAPES = {
    'broad': 'except Exception:\n    while True:\n        value=2',
    'specific': 'except TimeoutError:\n    while True:\n        value=2',
    'bare': 'except:\n    while True:\n        value=2',
    'finally': 'finally:\n    while True:\n        value=2',
}


@pytest.mark.parametrize('mode', ['gil', 'nogil'])
@pytest.mark.parametrize('case', ESCAPES)
def test_stop_interception_is_refused_or_terminates(real_app, mode, case):
    program = 'try:\n    while True:\n        value=1\n' + ESCAPES[case]
    # A preflight refusal must reject the entire batch, including this prefix.
    records = [{'source': "print('ADMISSION_PREFIX_EXECUTED')"},
               {'source': program, 'filename': case+'.py'}]
    process, receipt, output = real_app.batch('stop', records, mode=mode, deadline=0.15,
                                            expected=(1,), timeout=8)
    if receipt is None:
        log = (real_app.folder / 'stop/process.log').read_text()
        assert not output.exists()
        assert 'ADMISSION_PREFIX_EXECUTED' not in log.splitlines()
        assert 'unsupported_cancellation_control' in log or 'SourceAdmissionError' in log, log
    else:
        task = receipt['tasks'][1]
        assert task['execution_started'] and task['status'] == 'error'
        assert task['error']['type'] == 'TimeoutError'
        assert receipt['undo_recorded'] and not receipt['undo_error']
    assert not process['watchdog_killed']


@pytest.mark.parametrize('mode', ['gil', 'nogil'])
def test_deadline_unwinds_bounded_cleanup_and_preserves_partial_scene(real_app, mode):
    source = '''import bpy
bpy.ops.mesh.primitive_cube_add()
try:
    while True:
        value=1+1
finally:
    print('BOUNDED_CLEANUP_RAN')
'''
    _, receipt, output = real_app.batch('bounded', [{'source': source}], mode=mode,
                                      deadline=0.5, expected=(1,), timeout=8)
    assert receipt is not None
    task = receipt['tasks'][0]
    assert task['execution_started'] and task['error']['type'] == 'TimeoutError'
    assert task['stdout'].splitlines().count('BOUNDED_CLEANUP_RAN') == 1
    assert receipt['undo_recorded'] and not receipt['undo_error']
    real_app.python('partial-reopen', f'''import bpy
bpy.ops.wm.open_mainfile(filepath={str(output/'parallel-scripts.blend')!r},use_scripts=False)
assert len(bpy.context.scene.objects)==1
assert len(next(iter(bpy.context.scene.objects)).data.vertices)==8
''')
