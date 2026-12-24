# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the Windows glass and opacity scenarios with the app's bundled Python.

They read desktop pixels with NumPy and Pillow, which the scenario runner's own
Python may lack and the app always ships. Every scenario runs even if an
earlier one fails. The opacity scenarios compare exact pixels of the bare pill
and island, so the seasonal theme (snow, hat) is off for them and restored after.

The Scenes drawer stays CLOSED here, unlike the harness default: open, it slides
the toolbar and its own dark panel behind the island whose backdrop is measured.
No credits.
"""
import os
from pathlib import Path
import subprocess
import sys
import time

from windows_qa import HERE, binary, harness

SCENARIOS = ('windows_glass_e2e', 'windows_glass_lifecycle_e2e',
             'windows_transcript_opacity_e2e', 'windows_message_opacity_e2e')


def bundled_python():
    found = sorted(Path(binary()).parent.glob('*/python/bin/python.exe'))
    if not found:
        raise RuntimeError('The app has no bundled Python')
    return str(found[-1])


def close_drawer():
    qa = harness()
    qa.eval('''
if bpy.context.window_manager.mixar_scenes_drawer_target:
    w = drv.main_window()
    area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
    with bpy.context.temp_override(window=w, area=area):
        bpy.ops.view3d.scenes_drawer_toggle()
result = True''')
    qa.wait('int(bpy.context.window_manager.mixar_scenes_drawer_target) == 0', timeout=8)
    time.sleep(1)  # Let the slide finish.


def christmas(value=None):
    change = '' if value is None else f'\nbpy.context.window_manager.mixar_christmas_theme = {value}'
    return harness().eval(f'old = bpy.context.window_manager.mixar_christmas_theme{change}\nresult = old')


def main():
    python, root, failed = bundled_python(), Path(os.environ['QA_SCENARIO_OUT']), []
    close_drawer()
    for name in SCENARIOS:
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, QA_SCENARIO_OUT=str(folder), PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=os.pathsep.join([str(HERE), str(Path(os.environ['QA_HARNESS']) / 'scenarios')]))
        themed = 'opacity' in name and christmas()
        if themed:
            christmas(False)
            time.sleep(2)  # The island's tick takes the hat off and resizes the window.
        try:
            done = subprocess.run([python, str(HERE / f'{name}.py')], env=env, cwd=str(HERE), timeout=240,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            code, text = done.returncode, done.stdout.decode('utf-8', 'replace')
        except subprocess.TimeoutExpired as error:
            code, text = -1, 'timed out\n' + (error.stdout or b'').decode('utf-8', 'replace')
        finally:
            if themed:
                christmas(True)
        print('PASS' if code == 0 else 'FAIL', name, text[-1500:].strip() if code else text[-300:].strip(), flush=True)
        if code:
            failed.append(name)
    return int(bool(failed))


if __name__ == '__main__':
    sys.exit(main())
