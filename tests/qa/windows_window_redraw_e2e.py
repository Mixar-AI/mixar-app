# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay Win32 repaints and resizes in a fresh QA app with two 3D viewports."""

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

STEPS = 12
STATE = "bpy.app.driver_namespace['qa_window_redraw']"


def run(qa):
    if sys.platform != 'win32':
        from common import NotApplicable
        raise NotApplicable('Uses Win32 native windows')
    out = Path(os.environ['QA_SCENARIO_OUT'])
    pid = qa.eval("import os; result = os.getpid()")
    before = {w['hwnd'] for w in native.windows(pid)}
    other = qa.eval("""
host = drv.main_window()
before = {w.as_pointer() for w in bpy.context.window_manager.windows}
with bpy.context.temp_override(window=host):
    assert bpy.ops.wm.window_new_main() == {'FINISHED'}
other, = [w for w in bpy.context.window_manager.windows if w.as_pointer() not in before]
for w in (host, other):
    assert any(a.type == 'VIEW_3D' for a in w.screen.areas)
state = bpy.app.driver_namespace['qa_window_redraw'] = {
    'host': host.as_pointer(), 'other': other.as_pointer(), 'counts': [0, 0]}
def drawn():
    key = bpy.context.window.as_pointer()
    if key == state['host']:
        state['counts'][0] += 1
    if key == state['other']:
        state['counts'][1] += 1
state['handle'] = bpy.types.SpaceView3D.draw_handler_add(drawn, (), 'WINDOW', 'POST_PIXEL')
result = other.as_pointer()
""")
    try:
        time.sleep(0.6)
        hwnd, = [w['hwnd'] for w in native.windows(pid)
                 if w['hwnd'] not in before and not w.get('role')]
        native.resize(hwnd, 780, 580)
        native.move(hwnd, 530, 170)
        time.sleep(1.0)
        redraw = ctypes.WinDLL('user32', use_last_error=True).RedrawWindow
        redraw.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
        redraw.restype = wintypes.BOOL

        def sample(action):
            start = qa.eval(f"result = {STATE}['counts']")
            elapsed = time.perf_counter()
            for step in range(STEPS):
                if action == 'paint':
                    if not redraw(hwnd, None, None, 0x101):  # RDW_INVALIDATE | RDW_UPDATENOW
                        raise ctypes.WinError(ctypes.get_last_error())
                elif action == 'resize':
                    native.resize(hwnd, 780 if step % 2 else 820, 580)
                time.sleep(0.075)
            time.sleep(0.25)
            end = qa.eval(f"result = {STATE}['counts']")
            return dict(host=end[0] - start[0], other=end[1] - start[1],
                        seconds=round(time.perf_counter() - elapsed, 3))

        results = {name: sample(name) for name in ('idle', 'paint', 'resize')}
        print(results, flush=True)
        (out / 'redraws.json').write_text(json.dumps(results, indent=2), encoding='utf8')
        qa.snap(str(out / 'viewport.png'))
        for action in ('paint', 'resize'):
            assert results[action]['other'] >= STEPS // 2, results
            assert results[action]['host'] <= results['idle']['host'] + 1, results
        return results
    finally:
        qa.eval(f"""
state = bpy.app.driver_namespace.pop('qa_window_redraw')
bpy.types.SpaceView3D.draw_handler_remove(state['handle'], 'WINDOW')
win = next(w for w in bpy.context.window_manager.windows if w.as_pointer() == {other})
with bpy.context.temp_override(window=win):
    assert bpy.ops.wm.window_close() == {{'FINISHED'}}
""")


if __name__ == '__main__':
    run_scenario('windows_window_redraw', run)
