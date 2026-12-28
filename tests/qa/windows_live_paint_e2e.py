# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise Win32 move/resize paint delivery without taking control of the mouse."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import time

import windows_glass_fixture as native

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario  # noqa: E402

STATE = "bpy.app.driver_namespace['qa_live_paint']"


def run(qa):
    if sys.platform != 'win32':
        from common import NotApplicable
        raise NotApplicable('Uses native Win32 paint messages')

    user = ctypes.WinDLL('user32', use_last_error=True)
    user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    user.GetUpdateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
    pid = qa.eval("import os; result = os.getpid()")
    hwnd = max((w for w in native.windows(pid) if not w.get('role')),
               key=lambda w: w['rect'][2] - w['rect'][0])['hwnd']
    out = Path(os.environ['QA_SCENARIO_OUT'])
    qa.eval("""
import time
state = bpy.app.driver_namespace['qa_live_paint'] = {
    'window': drv.main_window().as_pointer(), 'draws': []}
def on_draw():
    if bpy.context.window.as_pointer() == state['window']:
        state['draws'].append(time.perf_counter())
state['handle'] = bpy.types.SpaceView3D.draw_handler_add(on_draw, (), 'WINDOW', 'POST_PIXEL')
""")
    try:
        time.sleep(2)
        results = {}
        for case in ('clean', 'damaged', 'clean_again'):
            start = qa.eval(f"import time; result = [time.process_time(), len({STATE}['draws'])]")
            begin = time.perf_counter()
            user.SendMessageW(hwnd, 0x0231, 0, 0)  # WM_ENTERSIZEMOVE
            try:
                if case == 'damaged':
                    for _ in range(8):
                        # RDW_INVALIDATE | RDW_UPDATENOW sends WM_PAINT synchronously.
                        if not user.RedrawWindow(hwnd, None, None, 0x101):
                            raise ctypes.WinError(ctypes.get_last_error())
                time.sleep(0.65)
                pending = bool(user.GetUpdateRect(hwnd, None, False))
            finally:
                released = time.perf_counter()
                user.SendMessageW(hwnd, 0x0232, 0, 0)  # WM_EXITSIZEMOVE
            cpu = qa.eval("import time; result = time.process_time()")
            duration = time.perf_counter() - begin
            time.sleep(0.2)
            draws = qa.eval(f"result = {STATE}['draws'][{start[1]}:]")
            results[case] = dict(pending=pending, cpu_pct=round(100 * (cpu - start[0]) / duration, 1),
                                 during=sum(t < released for t in draws),
                                 after=sum(t >= released for t in draws))
        print(results, flush=True)
        (out / 'paint.json').write_text(json.dumps(results, indent=2), encoding='utf8')
        assert not results['damaged']['pending'], results
        assert results['damaged']['after'] == 1, results
        assert results['clean_again']['after'] == 0, results
        assert results['damaged']['during'] == 0, results
    finally:
        qa.eval("""
state = bpy.app.driver_namespace.pop('qa_live_paint')
bpy.types.SpaceView3D.draw_handler_remove(state['handle'], 'WINDOW')
""")


if __name__ == '__main__':
    run_scenario('windows_live_paint', run)
