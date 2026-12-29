# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Validate Windows update helper results and the real cancellation toast.

Run against an isolated Windows QA app with QA_HARNESS, MIXAR_QA_PORT and
QA_SCENARIO_OUT set. Only the elevated installer is substituted by an argv
recorder or Win32 cancellation. No MSI is run; no app quit or restart occurs.
Also runs the install-directory lock wait (held, then released mid-wait), the
registry-first relaunch, MSI error extraction and the signer pin (both cases
are None when nothing on the machine is validly signed).
"""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario


def run(qa):
    out = Path(os.environ['QA_SCENARIO_OUT']).resolve()
    out.mkdir(parents=True, exist_ok=True)
    code = f"""
import os, sys, threading
assert os.environ.get('MIXAR_QA') == '1'
sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
import windows_update_probe as probe
from mixar.modules.common.updates.core import win_installer
probe.results = []
probe.error = None
out, python = {str(out)!r}, {sys.executable!r}
def work():
    try:
        for cancelled, label in [(False, 'spaces'), (True, 'cancel')]:
            probe.results.append(probe.run_batch_case(
                win_installer, os.path.join(out, label), python, cancelled=cancelled))
        probe.results.append(probe.run_wait_case(
            win_installer, os.path.join(out, 'app-exits'), python, app_exits_after=5))
        probe.results.append(probe.run_wait_case(
            win_installer, os.path.join(out, 'app-stays'), python))
        probe.results.append(probe.run_lock_case(
            win_installer, os.path.join(out, 'locked'), python))
        probe.results.append(probe.run_lock_case(
            win_installer, os.path.join(out, 'released'), python, release_after=10))
        probe.results.append(probe.run_finish_case(win_installer, os.path.join(out, 'registry')))
        probe.results.append(probe.run_finish_case(
            win_installer, os.path.join(out, 'msi-error'), install_exit='1603',
            msi_log_text='Product: Mixar -- Error 1925. Insufficient privileges.'))
        for matching, label in [(True, 'signer-match'), (False, 'signer-mismatch')]:
            probe.results.append(probe.run_signer_case(
                win_installer, os.path.join(out, label), python, matching=matching))
    except Exception as exc:
        probe.error = repr(exc)
probe.worker = threading.Thread(target=work, daemon=True)
probe.worker.start()
result=True
"""
    qa.eval(code)
    qa.wait("not __import__('windows_update_probe').worker.is_alive()", timeout=300)
    result = qa.eval('import windows_update_probe as p; result={"cases":p.results,"error":p.error}')
    assert result['error'] is None, result
    assert len(result['cases']) == 10, result
    errors = [case['msi_error'] for case in result['cases'] if case and 'msi_error' in case]
    assert errors == ['1925'], result
    # Feed the actual generated result file through the existing startup
    # reader and renderer. Restore the staging lookup immediately afterwards.
    cancelled_dir = result['cases'][1]['staging_dir']
    toast = qa.eval(f"""
from mixar.modules.common.updates.core import install_flow, installer, result_report, toasts
from mixar.modules.common.notifications.store import get_notification_store
from mixar.modules.common.updates.constants import UPDATE_NOTIFICATION_ID
saved_read = install_flow.read_previous_result
saved_capture = result_report._capture_result
try:
    install_flow.read_previous_result = lambda: installer.consume_result({cancelled_dir!r})
    result_report._capture_result = lambda *args: None
    toasts.report_previous_update_result()
finally:
    install_flow.read_previous_result = saved_read
    result_report._capture_result = saved_capture
item=next(i for i in get_notification_store().get_visible() if i.id == UPDATE_NOTIFICATION_ID)
result={{'title':item.title,'body':item.body,'actions':[a.label for a in item.actions]}}
""")
    assert toast['title'] == 'Update was not installed', toast
    assert 'cancelled' in toast['body'], toast
    assert toast['actions'] == ['Download'], toast
    qa.snap(str(out / 'cancelled-update.png'))
    assert not (Path(cancelled_dir) / 'update-result.txt').exists()
    result['toast'] = toast
    (out / 'verdict.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    run_scenario('windows_update_helper', run)
