# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the Windows UI replays that define run() but have no entry point.

windows_ui_capture.py runs one of them with desktop captures and needs NumPy.
This runs them all with the app's own screenshots and no extra packages. Every
replay runs even if an earlier one fails. No credits.
"""
import importlib
import os
from pathlib import Path
import sys
import traceback

HARNESS = Path(os.environ['QA_HARNESS'])
sys.path[:0] = [str(HARNESS), str(HARNESS / 'scenarios')]
from lib import QA  # noqa: E402

REPLAYS = ('windows_direct_open_e2e', 'windows_moodboard_hit_zones_e2e', 'windows_workflow_ui_e2e')


def main():
    root = Path(os.environ['QA_SCENARIO_OUT'])
    failed = []
    for name in REPLAYS:
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        os.environ['QA_SCENARIO_OUT'] = str(folder)
        try:
            qa = QA()
            module = importlib.import_module(name)
            if name == 'windows_moodboard_hit_zones_e2e':
                from windows_moodboard_navigation import adapt
                adapt(module, qa, folder)
            print('PASS', name, str(module.run(qa))[:600], flush=True)
        except Exception:
            failed.append(name)
            print('FAIL', name, traceback.format_exc()[-1500:], flush=True)
    return int(bool(failed))


if __name__ == '__main__':
    sys.exit(main())
