# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the Windows glass and opacity scenarios with the app's bundled Python.

They read desktop pixels with NumPy and Pillow, which the scenario runner's own
Python may lack and the app always ships. Every scenario runs even if an
earlier one fails. No credits.
"""
import os
from pathlib import Path
import subprocess
import sys

from windows_qa import HERE, binary

SCENARIOS = ('windows_glass_e2e', 'windows_glass_lifecycle_e2e',
             'windows_transcript_opacity_e2e', 'windows_message_opacity_e2e')


def bundled_python():
    found = sorted(Path(binary()).parent.glob('*/python/bin/python.exe'))
    if not found:
        raise RuntimeError('The app has no bundled Python')
    return str(found[-1])


def main():
    python, root, failed = bundled_python(), Path(os.environ['QA_SCENARIO_OUT']), []
    for name in SCENARIOS:
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, QA_SCENARIO_OUT=str(folder), PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=os.pathsep.join([str(HERE), str(Path(os.environ['QA_HARNESS']) / 'scenarios')]))
        try:
            done = subprocess.run([python, str(HERE / f'{name}.py')], env=env, cwd=str(HERE), timeout=240,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            code, text = done.returncode, done.stdout.decode('utf-8', 'replace')
        except subprocess.TimeoutExpired as error:
            code, text = -1, 'timed out\n' + (error.stdout or b'').decode('utf-8', 'replace')
        print('PASS' if code == 0 else 'FAIL', name, text[-1500:].strip() if code else text[-300:].strip(), flush=True)
        if code:
            failed.append(name)
    return int(bool(failed))


if __name__ == '__main__':
    sys.exit(main())
