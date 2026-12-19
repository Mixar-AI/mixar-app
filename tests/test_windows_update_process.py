# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise updater argument parsing and error policy in real PowerShell.

Only the elevated installer boundary is substituted. No MSI is executed and
no administrator prompt appears; successful starts launch an argv recorder.
The generated helper also runs its install-directory lock wait, the
registry-first relaunch, MSI error extraction and the signer pin
(``tests/qa/windows_update_probe.py``), and the native process table and
terminate run against real processes.
"""
import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mixar.modules.common.updates.core import win_installer


pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows PowerShell integration')

RECORDER = """
import json, os, sys
from pathlib import Path
Path(os.environ['QA_INSTALL_ARGS']).write_text(json.dumps(sys.argv[1:]))
sys.exit(int(os.environ['QA_INSTALL_EXIT']))
"""

LAUNCH = """
function Start-Process {
    [CmdletBinding()]
    param($FilePath, $ArgumentList, $Verb, [switch]$Wait, [switch]$PassThru)
    if($FilePath -ne ($env:SYS32 + '\\msiexec.exe') -or $Verb -ne 'RunAs' -or !$Wait -or !$PassThru)
        {throw 'Unexpected installer invocation'}
    Microsoft.PowerShell.Management\\Start-Process -FilePath $env:QA_PYTHON `
        -ArgumentList (@(([char]34 + $env:QA_RECORDER + [char]34)) + $ArgumentList) `
        -Wait -PassThru -WindowStyle Hidden
}
"""


# Helper v7 (#2079): any Start-Process shape; records each call's Verb and
# answers QA_EXIT_PLAIN without the prompt, QA_EXIT_RUNAS with it.
LAUNCH_SCOPED = """
function Start-Process {
    [CmdletBinding()]
    param($FilePath, $ArgumentList, $Verb, [switch]$Wait, [switch]$PassThru)
    if($FilePath -ne ($env:SYS32 + '\\msiexec.exe') -or !$Wait -or !$PassThru)
        {throw 'Unexpected installer invocation'}
    Add-Content -LiteralPath $env:QA_VERBS -Value ('verb=' + $Verb)
    if($Verb -eq 'RunAs'){$env:QA_INSTALL_EXIT=$env:QA_EXIT_RUNAS}else{$env:QA_INSTALL_EXIT=$env:QA_EXIT_PLAIN}
    Microsoft.PowerShell.Management\\Start-Process -FilePath $env:QA_PYTHON `
        -ArgumentList (@(([char]34 + $env:QA_RECORDER + [char]34)) + $ArgumentList) `
        -Wait -PassThru -WindowStyle Hidden
}
"""


def run_snippet(tmp_path, prefix, *, exit_code=0, **extra_env):
    recorder = tmp_path / 'record arguments.py'
    recorder.write_text(RECORDER, encoding='utf-8')
    result = tmp_path / 'arguments.json'
    installer = str(tmp_path / 'User Name' / 'Mixar Update.msi')
    log = str(tmp_path / 'User Name' / 'installer log.txt')
    system32 = os.path.join(os.environ['SystemRoot'], 'System32')
    env = dict(os.environ, QA_PYTHON=sys.executable, QA_RECORDER=str(recorder),
               QA_INSTALL_ARGS=str(result), QA_INSTALL_EXIT=str(exit_code),
               MSI=installer, MSILOG=log, SYS32=system32, **extra_env)
    encoded = base64.b64encode((prefix + win_installer._PS_INSTALL).encode('utf-16le')).decode()
    process = subprocess.run(
        [os.path.join(system32, 'WindowsPowerShell', 'v1.0', 'powershell.exe'),
         '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
        env=env, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return process, result, installer, log


@pytest.mark.parametrize('exit_code', [0, 3010, 1603])
def test_paths_are_single_arguments_and_installer_status_is_preserved(tmp_path, exit_code):
    process, result, installer, log = run_snippet(tmp_path, LAUNCH, exit_code=exit_code)
    assert process.returncode == exit_code, process.stderr
    assert json.loads(result.read_text()) == [
        '/i', installer, '/passive', '/norestart', 'REBOOT=ReallySuppress',
        'LAUNCHAPP=0', '/l*v', log,
    ]


@pytest.mark.parametrize('native_error, expected', [(1223, 1602), (5, 1)])
def test_launch_errors_never_report_success(tmp_path, native_error, expected):
    prefix = """
function Start-Process {
    [CmdletBinding()]
    param($FilePath, $ArgumentList, $Verb, [switch]$Wait, [switch]$PassThru)
    Write-Error -Exception ([System.ComponentModel.Win32Exception]::new(ERROR_CODE))
}
""".replace('ERROR_CODE', str(native_error))
    process, result, _, _ = run_snippet(tmp_path, prefix)
    assert process.returncode == expected, process.stderr
    assert not result.exists()


def test_missing_process_status_is_a_failure(tmp_path):
    prefix = """
function Start-Process {
    [CmdletBinding()]
    param($FilePath, $ArgumentList, $Verb, [switch]$Wait, [switch]$PassThru)
}
"""
    process, result, _, _ = run_snippet(tmp_path, prefix)
    assert process.returncode == 1
    assert not result.exists()


def _run_scoped(tmp_path, *, elevate, fallback, plain, runas, props=''):
    verbs, note = tmp_path / 'verbs.txt', tmp_path / 'elevation.txt'
    process, result, installer, log = run_snippet(
        tmp_path, LAUNCH_SCOPED, ELEVATE=elevate, ELEVATEFALLBACK=fallback,
        MSIPROPS=props, ELEVNOTE=str(note), QA_VERBS=str(verbs),
        QA_EXIT_PLAIN=str(plain), QA_EXIT_RUNAS=str(runas))
    calls = verbs.read_text().split() if verbs.exists() else []
    noted = note.read_text().strip() if note.exists() else ''
    return process, json.loads(result.read_text()), calls, noted, installer, log


def test_per_user_install_runs_msiexec_without_the_prompt(tmp_path):
    process, args, calls, noted, installer, log = _run_scoped(
        tmp_path, elevate='0', fallback='0', plain=0, runas=99)
    assert process.returncode == 0, process.stderr
    assert calls == ['verb='] and noted == 'elevation=none'
    assert args == ['/i', installer, '/passive', '/norestart', 'REBOOT=ReallySuppress',
                    'LAUNCHAPP=0', '/l*v', log]


def test_policy_refusal_is_retried_once_with_the_prompt(tmp_path):
    process, _, calls, noted, _, _ = _run_scoped(
        tmp_path, elevate='0', fallback='1', plain=1625, runas=0)
    assert process.returncode == 0, process.stderr
    assert calls == ['verb=', 'verb=RunAs'] and noted == 'elevation=fallback'


def test_policy_refusal_without_fallback_is_reported(tmp_path):
    process, _, calls, noted, _, _ = _run_scoped(
        tmp_path, elevate='0', fallback='0', plain=1625, runas=0)
    assert process.returncode == 1625
    assert calls == ['verb='] and noted == 'elevation=none'


def test_machine_install_elevates_with_allusers(tmp_path):
    process, args, calls, noted, _, _ = _run_scoped(
        tmp_path, elevate='1', fallback='0', plain=99, runas=3010, props='ALLUSERS=1')
    assert process.returncode == 3010, process.stderr
    assert calls == ['verb=RunAs'] and noted == 'elevation=runas'
    assert args[-1] == 'ALLUSERS=1'


SEQ_RECORDER = """
import json, os, sys
from pathlib import Path
plan_path = Path(os.environ['QA_SEQ_PLAN'])
step_path = Path(os.environ['QA_SEQ_STEP'])
plan = json.loads(plan_path.read_text(encoding='utf-8'))
idx = int(step_path.read_text(encoding='utf-8')) if step_path.exists() else 0
step_path.write_text(str(idx + 1), encoding='utf-8')
item = plan[min(idx, len(plan) - 1)]
if item.get('log') is not None:
    log_path = Path(os.environ['MSILOG'])
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(item['log'], encoding='utf-8')
sys.exit(int(item['exit']))
"""

LAUNCH_SEQ = """
function Start-Process {
    [CmdletBinding()]
    param($FilePath, $ArgumentList, $Verb, [switch]$Wait, [switch]$PassThru)
    if($FilePath -ne ($env:SYS32 + '\\msiexec.exe') -or !$Wait -or !$PassThru)
        {throw 'Unexpected installer invocation'}
    Add-Content -LiteralPath $env:QA_VERBS -Value ('verb=' + $Verb)
    Microsoft.PowerShell.Management\\Start-Process -FilePath $env:QA_PYTHON `
        -ArgumentList (@(([char]34 + $env:QA_SEQ_RECORDER + [char]34)) + $ArgumentList) `
        -Wait -PassThru -WindowStyle Hidden
}
"""


def _run_sequence(tmp_path, plan, *, elevate='0', fallback='0', retries='2', delay='0'):
    tmp_path.mkdir(parents=True, exist_ok=True)
    recorder = tmp_path / 'seq recorder.py'
    recorder.write_text(SEQ_RECORDER, encoding='utf-8')
    plan_path = tmp_path / 'plan.json'
    plan_path.write_text(json.dumps(plan), encoding='utf-8')
    step_path = tmp_path / 'step.txt'
    verbs = tmp_path / 'verbs.txt'
    note = tmp_path / 'elevation.txt'
    prev_log = tmp_path / 'User Name' / 'msi-install.prev.log'
    process, _, _, log = run_snippet(
        tmp_path, LAUNCH_SEQ, ELEVATE=elevate, ELEVATEFALLBACK=fallback,
        ELEVNOTE=str(note), MSIPREVLOG=str(prev_log),
        MSI1310RETRIES=retries, MSI1310DELAY=delay,
        QA_SEQ_RECORDER=str(recorder), QA_SEQ_PLAN=str(plan_path),
        QA_SEQ_STEP=str(step_path), QA_VERBS=str(verbs))
    calls = verbs.read_text().split() if verbs.exists() else []
    noted = note.read_text().splitlines() if note.exists() else []
    return process, calls, noted, Path(log), prev_log


def test_transient_msi_1310_retries_and_succeeds(tmp_path):
    log1 = 'MSI (s): Product: Mixar -- Error 1310. Error writing to file: a.dll.\n'
    process, calls, noted, log, prev = _run_sequence(
        tmp_path, [{'exit': 1603, 'log': log1}, {'exit': 0, 'log': 'ok\n'}])
    assert process.returncode == 0, process.stderr
    assert calls == ['verb=', 'verb=']
    assert noted == ['elevation=none', 'msi_retries=1']
    assert 'Error 1310.' in prev.read_text(encoding='utf-8')
    assert log.read_text(encoding='utf-8') == 'ok\n'
    assert 'retrying (1/2)' in process.stdout.decode('utf-8', 'replace')


def test_persistent_msi_1310_stops_after_max_retries(tmp_path):
    log1310 = 'MSI (s): Product: Mixar -- Error 1310. Error writing to file: a.dll.\n'
    process, calls, noted, _, _ = _run_sequence(
        tmp_path, [{'exit': 1603, 'log': log1310}])
    assert process.returncode == 1603, process.stderr
    assert calls == ['verb=', 'verb=', 'verb=']
    assert noted == ['elevation=none', 'msi_retries=2']
    out = process.stdout.decode('utf-8', 'replace')
    assert 'retrying (1/2)' in out and 'retrying (2/2)' in out


def test_non_1310_1603_and_elevated_1310_do_not_retry(tmp_path):
    log1304 = 'Info 1310. Error writing to file: a.dll.\nError 1304. Error writing to file: a.dll.\n'
    process, calls, noted, _, _ = _run_sequence(
        tmp_path / 'a', [{'exit': 1603, 'log': log1304}])
    assert process.returncode == 1603
    assert calls == ['verb=']
    assert noted == ['elevation=none']

    log1310 = 'MSI (s): Product: Mixar -- Error 1310. Error writing to file: a.dll.\n'
    process, calls, noted, _, _ = _run_sequence(
        tmp_path / 'b', [{'exit': 1603, 'log': log1310}], elevate='1')
    assert process.returncode == 1603
    assert calls == ['verb=RunAs']
    assert noted == ['elevation=runas']

    process, calls, noted, _, _ = _run_sequence(
        tmp_path / 'c', [{'exit': 1625, 'log': ''}, {'exit': 1603, 'log': log1310}],
        elevate='0', fallback='1')
    assert process.returncode == 1603
    assert calls == ['verb=', 'verb=RunAs']
    assert noted == ['elevation=fallback']


@pytest.mark.parametrize('cancelled', [False, True])
def test_generated_batch_records_outcome_and_keeps_cancelled_installer(tmp_path, cancelled):
    from tests.qa.windows_update_probe import run_batch_case

    run_batch_case(win_installer, tmp_path, sys.executable, cancelled=cancelled)


@pytest.mark.parametrize('cancelled', [False, True])
def test_helper_deletes_the_in_progress_marker(tmp_path, cancelled):
    """_run_helper plants update-in-progress.json and fails if it survives;
    the timeout, locked and verify paths are covered by their own cases."""
    from tests.qa.windows_update_probe import run_batch_case

    run_batch_case(win_installer, tmp_path, sys.executable, cancelled=cancelled)
    assert not (tmp_path / 'User Name' / win_installer.HELPER_MARKER_NAME).exists()


def test_helper_waits_for_a_live_app_before_installing(tmp_path):
    from tests.qa.windows_update_probe import run_wait_case

    run_wait_case(win_installer, tmp_path, sys.executable, app_exits_after=5)


def test_helper_gives_up_on_an_app_that_never_exits(tmp_path):
    from tests.qa.windows_update_probe import run_wait_case

    run_wait_case(win_installer, tmp_path, sys.executable)


def test_lock_wait_names_the_holder_and_does_not_install(tmp_path):
    from tests.qa.windows_update_probe import run_lock_case

    run_lock_case(win_installer, tmp_path, sys.executable)


def test_lock_released_during_the_wait_installs(tmp_path):
    from tests.qa.windows_update_probe import run_lock_case

    run_lock_case(win_installer, tmp_path, sys.executable, release_after=10)


def test_a_respawned_connector_is_ended_and_the_install_proceeds(tmp_path):
    from tests.qa.windows_update_probe import run_connector_case

    run_connector_case(win_installer, tmp_path, sys.executable)


def test_finish_relaunches_the_registered_install_first(tmp_path):
    from tests.qa.windows_update_probe import run_finish_case

    assert 'msi_error' not in run_finish_case(win_installer, tmp_path)


def test_finish_records_the_msi_error(tmp_path):
    from tests.qa.windows_update_probe import run_finish_case

    record = run_finish_case(
        win_installer, tmp_path, install_exit='1603',
        msi_log_text='MSI (s) (A0:B4) [12:00:00:000]: Product: Mixar -- Error 1925. '
                     'You do not have sufficient privileges.\n')
    assert record['msi_error'] == '1925'


def test_finish_after_an_install_on_quit_stays_closed(tmp_path):
    from tests.qa.windows_update_probe import run_finish_case

    record = run_finish_case(win_installer, tmp_path, relaunch_mode='0')
    assert record['relaunch_kind'] == 'skipped'


def test_finish_after_an_install_on_quit_reopens_a_turned_away_launch(tmp_path):
    from tests.qa.windows_update_probe import run_finish_case

    record = run_finish_case(win_installer, tmp_path, relaunch_mode='0', turned_away=True,
                             python=sys.executable)
    assert record['relaunch_kind'] == 'registry'


@pytest.mark.parametrize('relaunch_mode', ['1', '0'])
def test_finish_copes_with_no_reopen_path(tmp_path, relaunch_mode):
    from tests.qa.windows_update_probe import run_finish_case

    run_finish_case(win_installer, tmp_path, relaunch_mode=relaunch_mode, reopen=False)


@pytest.mark.parametrize('matching', [True, False])
def test_reverify_accepts_only_the_pinned_signer(tmp_path, matching):
    from tests.qa.windows_update_probe import run_signer_case

    if run_signer_case(win_installer, tmp_path, sys.executable, matching=matching) is None:
        pytest.skip('no validly signed file to stand in for the installer')


def test_native_process_table_sees_this_process_and_its_child():
    from mixar.modules.common.updates.core import win_processes

    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                             creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        rows = {row['pid']: row for row in win_processes._process_table()}
        me, kid = rows[os.getpid()], rows[child.pid]
        assert me['ppid'] == os.getppid()
        assert os.path.isabs(me['path']) and isinstance(me['created'], int)
        assert kid['ppid'] == os.getpid() and kid['created'] >= me['created']
        assert kid['name'].lower().startswith('python')
        assert win_processes.terminate(win_processes.Holder(
            win_processes.OTHER, kid['name'], child.pid, kid['created']))
        child.wait(timeout=10)
    finally:
        child.kill()


@pytest.mark.parametrize('held_s', [2.5, None])
def test_result_move_retries_while_the_result_file_is_held(tmp_path, held_s):
    """An antivirus scan holding update-result.txt (open without delete sharing,
    so a rename over it fails): the helper retries the move about once a second,
    up to 5 tries, and sets RESULT_PUBLISHED only once the move lands."""
    import threading
    import time

    script = win_installer.build_script(
        installer_path=str(tmp_path / 'x.msi'), staging_dir=str(tmp_path), version='9.9.9',
        pid=42, relaunch_candidates=[], require_signature=False)
    first = 'call :result started pending\n'
    cut = script.index(first) + len(first)
    script = (script[:cut] + 'if defined RESULT_PUBLISHED (echo published) else (echo unpublished)\n'
              'exit /b 0\n' + script[script.index('\n:result\n') + 1:])
    path = tmp_path / 'publish.cmd'
    path.write_text(script, encoding='ascii', newline='\r\n')
    result = tmp_path / 'update-result.txt'
    result.write_text('stage=old\n', encoding='ascii')
    env = dict(os.environ, RESULT=str(result), RESULTTMP=str(result) + '.tmp',
               VERSION='9.9.9', ATTEMPT='a1')
    holder = open(result, 'rb')
    if held_s:
        threading.Timer(held_s, holder.close).start()
    try:
        begun = time.monotonic()
        process = subprocess.run(
            [os.path.join(os.environ['SystemRoot'], 'System32', 'cmd.exe'), '/d', '/c', str(path)],
            env=env, capture_output=True, text=True, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW)
        elapsed = time.monotonic() - begun
    finally:
        holder.close()
    assert process.returncode == 0, process.stderr
    if held_s:
        assert process.stdout.strip() == 'published', process.stdout
        assert 'stage=started' in result.read_text(encoding='ascii')
        assert elapsed >= held_s - 0.5, elapsed
    else:
        # Five failed tries, four waits of about a second between them.
        assert process.stdout.strip() == 'unpublished', process.stdout
        assert result.read_text(encoding='ascii') == 'stage=old\n'
        assert 3 <= elapsed < 20, elapsed
