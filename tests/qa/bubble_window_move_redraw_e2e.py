# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Moving the Agent island or pill redraws nothing.

QA_HARNESS=/path/to/harness MIXAR_QA_PORT=4777 python3 tests/qa/bubble_window_move_redraw_e2e.py

Requires a fresh isolated app built from this checkout (macOS or Windows): the
window-move handler is native. A drag of the island is a stream of window
moves, and each one used to refresh every screen and redraw every region of
every window, the 3D viewport included, so the island fell behind the pointer.

The scenario replays what a drag does to the app. It changes the window's
origin once per 60 Hz tick through the OS (AppKit ``setFrameOrigin:``, Win32
``SetWindowPos``), which raises the same move events a drag raises, and counts
the main viewport's redraws. Each viewport redraw sleeps ``HEAVY_MS`` so a
redraw storm shows in the tick times as it does in a heavy scene. It asserts,
for the open island and for the resting pill:

* the window really moved and Blender tracked its position;
* the moves caused no viewport redraw beyond an idle control run;
* the main loop kept its idle cadence.

It then resizes the island through the OS, as an edge drag does, and asserts
that a size change still refreshes, so the move-only rule cannot hide a resize;
and expands it with its own button, which sizes and lays out the window itself.
Screenshots of the island and pill are taken without a redraw first, so they
show what the moves left on screen.

On Windows the scenario is the drag itself: the island's drag calls
``SetWindowPos`` per mouse move. On macOS the harness cannot perform the OS
drag: ``performWindowDragWithEvent:`` follows the hardware pointer, and posting
pointer events needs Accessibility permission. Check that by hand: open a heavy
scene, drag the island by its header and the resting pill, and watch that both
stay under the pointer. No agent requests are made.
"""
import json
import os
from pathlib import Path
import sys
import time

# The harness's scenario runner (and the Windows QA box) runs a copy of this file
# from its own scenarios folder, where lib.py sits beside it.
_HARNESS = os.environ.get('QA_HARNESS')
sys.path.insert(0, str(Path(_HARNESS) / 'scenarios' if _HARNESS else Path(__file__).resolve().parent))
from lib import QA  # noqa: E402

OUT = Path(os.environ.get('BUBBLE_MOVE_QA_OUT') or os.environ.get('QA_SCENARIO_OUT')
           or '/tmp/mixar-bubble-move').resolve()
STEPS = 60
STEP_PX = 3
GROW = 40
HEAVY_MS = 30
DRAWS = "bpy.app.driver_namespace['qa_bubble_move']['draws']"

# Both snippets run inside the app. COUNTER counts main-viewport redraws.
COUNTER = r'''
import time
ns = bpy.app.driver_namespace
state = ns['qa_bubble_move'] = {'done': False, 'error': None, 'ticks': [], 'draws': 0,
                                'travel': 0}
if ns.get('qa_bubble_move_handle'):
    bpy.types.SpaceView3D.draw_handler_remove(ns['qa_bubble_move_handle'], 'WINDOW')
def _viewport_drawn():
    state['draws'] += 1
    time.sleep(HEAVY_MS / 1000.0)
ns['qa_bubble_move_handle'] = bpy.types.SpaceView3D.draw_handler_add(
    _viewport_drawn, (), 'WINDOW', 'POST_PIXEL')
result = None
'''

# PILL picks the window: the pill's area has no TOOLS region.
FIND = r'''
def _bubble_window(pill):
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'AGENT_BUBBLE' and (
                    not any(r.type == 'TOOLS' for r in area.regions)) == pill:
                return win
    return None
'''

BOX = FIND + r'''
win = _bubble_window(PILL)
result = [win.x, win.y, win.width, win.height] if win else None
'''

# The window's size and its one area's: the area must fill the window.
LAYOUT = FIND + r'''
win = _bubble_window(PILL)
area = win.screen.areas[0]
result = [win.width, win.height, area.width, area.height]
'''

# The window as it stands on screen. The harness's `snap` redraws every area
# before it captures, which would hide a window left stale.
RAW = FIND + r'''
win = _bubble_window(PILL)
# A window-only override: Blender refuses to override with a temporary screen.
with bpy.context.temp_override(window=win):
    bpy.ops.screen.screenshot(filepath=PATH)
result = PATH
'''

# The bubble window's OS window: move(dx) and grow(dw), both from where it stood.
OSWIN = r'''
import ctypes, ctypes.util, platform, sys

def _os_window_darwin(win):
    objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library('objc'))
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    class Rect(ctypes.Structure):
        _fields_ = [(n, ctypes.c_double) for n in 'xywh']
    class Point(ctypes.Structure):
        _fields_ = [(n, ctypes.c_double) for n in 'xy']
    def msg(obj, name, restype=ctypes.c_void_p, argtypes=(), *args):
        # Intel returns a struct this size through objc_msgSend_stret.
        send = (objc.objc_msgSend_stret if restype is Rect and platform.machine() == 'x86_64'
                else objc.objc_msgSend)
        fn = ctypes.cast(send, ctypes.CFUNCTYPE(
            restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes))
        return fn(obj, objc.sel_registerName(name.encode()), *args)
    app = msg(objc.objc_getClass(b'NSApplication'), 'sharedApplication')
    windows = msg(app, 'windows')
    for i in range(msg(windows, 'count', ctypes.c_ulong)):
        ns = msg(windows, 'objectAtIndex:', ctypes.c_void_p, (ctypes.c_ulong,), i)
        frame = msg(ns, 'frame', Rect)
        if abs(frame.w - win.width) < 1.5 and abs(frame.h - win.height) < 1.5:
            return {
                'move': lambda dx: msg(ns, 'setFrameOrigin:', None, (Point,),
                                       Point(frame.x + dx, frame.y)),
                'grow': lambda dw: msg(ns, 'setFrame:display:', None, (Rect, ctypes.c_bool),
                                       Rect(frame.x, frame.y, frame.w + dw, frame.h), True),
            }
    return None

def _os_window_win32(win):
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    each_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    rect_p = ctypes.POINTER(wintypes.RECT)
    user32.EnumWindows.argtypes = [each_type, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClientRect.argtypes = [wintypes.HWND, rect_p]
    user32.GetWindowRect.argtypes = [wintypes.HWND, rect_p]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    found = []
    pid = ctypes.windll.kernel32.GetCurrentProcessId()
    def each(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        rect = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        if (owner.value == pid and user32.IsWindowVisible(hwnd)
                and abs(rect.right - win.width) <= 2 and abs(rect.bottom - win.height) <= 2):
            found.append(hwnd)
        return True
    user32.EnumWindows(each_type(each), 0)
    if not found:
        return None
    hwnd, rect = found[0], wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    wide, high = rect.right - rect.left, rect.bottom - rect.top
    return {
        # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE: what the island's own drag sends.
        'move': lambda dx: user32.SetWindowPos(hwnd, None, rect.left + dx, rect.top, 0, 0, 0x15),
        # SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE
        'grow': lambda dw: user32.SetWindowPos(hwnd, None, 0, 0, wide + dw, high, 0x16),
    }

def _os_window(win):
    return (_os_window_darwin if sys.platform == 'darwin' else _os_window_win32)(win)
'''

# MODE is 'control' or 'move'.
PROBE = COUNTER + FIND + OSWIN + r'''
win = _bubble_window(PILL)
move = None
if win is None:
    state['error'] = 'no bubble window'
elif MODE == 'move':
    move = (_os_window(win) or {}).get('move')
    if move is None:
        state['error'] = 'no OS window matches the bubble window'
if state['error']:
    state['done'] = True
else:
    start_x = win.x
    step = [0]
    def tick():
        state['ticks'].append(time.perf_counter())
        state['travel'] = max(state['travel'], abs(win.x - start_x))
        k = step[0]
        step[0] += 1
        if k > STEPS:
            state['done'] = True
            return None
        if move is not None:
            # Out and back, ending where it started.
            move(STEP_PX * (k if k <= STEPS // 2 else STEPS - k))
        return 1.0 / 60.0
    bpy.app.timers.register(tick, first_interval=0.5)
result = state['error']
'''

# Resizes the open island through the OS, as an edge drag does, and keeps the
# way back. GROW is in the window's own units.
RESIZE = FIND + OSWIN + r'''
win = _bubble_window(False)
place = _os_window(win) if win else None
if place:
    bpy.app.driver_namespace['qa_bubble_move_place'] = place
    place['grow'](GROW)
result = win.width if place else None
'''

READ = r'''
state = bpy.app.driver_namespace['qa_bubble_move']
ticks = state['ticks']
gaps = sorted((b - a) * 1000.0 for a, b in zip(ticks, ticks[1:]))
result = {'error': state['error'], 'viewport_redraws': state['draws'],
          'travel_px': state['travel'],
          'tick_ms_median': round(gaps[len(gaps) // 2], 1) if gaps else None,
          'tick_ms_max': round(gaps[-1], 1) if gaps else None,
          'seconds': round(ticks[-1] - ticks[0], 2) if len(ticks) > 1 else None}
'''


def steady(read, still, timeout, what):
    """Wait until `read()` has returned the same value for `still` seconds."""
    last, since, deadline = None, time.monotonic(), time.monotonic() + timeout
    while time.monotonic() < deadline:
        value, now = read(), time.monotonic()
        if value != last:
            last, since = value, now
        elif value is not None and now - since >= still:
            return value
        time.sleep(0.1)
    raise AssertionError((what, last))


def settle(qa, pill):
    """Opening, collapsing and re-seating all move the window: wait them out."""
    return steady(lambda: qa.eval(f'PILL={pill!r}\n' + BOX), 0.75, 20.0,
                  'the bubble window did not settle')


def quiet(qa):
    """Wait until the main viewport has stopped redrawing, so the control run is
    idle: a freshly started app is still loading its interface. Returns the
    redraw count the counter stands at."""
    qa.eval('HEAVY_MS=0\n' + COUNTER)
    try:
        return steady(lambda: qa.eval(f'result={DRAWS}'), 1.5, 120.0,
                      'the main viewport never stopped redrawing')
    except AssertionError:
        qa.cmd('snap', path=str(OUT / '00-viewport-never-idle.png'))
        raise


def raw_snap(qa, pill, name):
    return qa.eval(f'PILL={pill!r}; PATH={str(OUT / name)!r}\n' + RAW)


def fills_window(layout):
    """Area pixels per window unit, the same on both axes when the area fills it."""
    wide, high, area_wide, area_high = layout
    return abs(area_wide / wide - area_high / high) < 0.02


def probe(qa, mode, pill):
    settle(qa, pill)
    quiet(qa)
    header = f'MODE={mode!r}; PILL={pill!r}; STEPS={STEPS}; STEP_PX={STEP_PX}; HEAVY_MS={HEAVY_MS}\n'
    error = qa.eval(header + PROBE)
    assert error is None, error
    qa.wait("bpy.app.driver_namespace['qa_bubble_move']['done']", timeout=60)
    return qa.eval(READ)


def check_moves(control, moved, what):
    # Out and back over STEPS ticks: the window travels half of them.
    assert moved['travel_px'] >= STEP_PX * STEPS // 4, (what, moved)
    assert moved['viewport_redraws'] <= control['viewport_redraws'] + 2, (what, control, moved)
    # Half a frame over the idle cadence, which is the OS timer's, not a fixed 16.7 ms.
    assert moved['tick_ms_median'] <= control['tick_ms_median'] + 8.0, (what, control, moved)
    assert moved['seconds'] <= control['seconds'] + 0.5, (what, control, moved)


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.eval('''
import os
assert os.environ.get('MIXAR_QA') == '1'
result=True
''')
    # The hover heartbeat polls the real pointer and can collapse the island.
    qa.eval('''
from mixar.modules.agent_bubble.ui.operators import hover_ops
if bpy.app.timers.is_registered(hover_ops._hover_tick):
    bpy.app.timers.unregister(hover_ops._hover_tick)
''')
    expanded = False
    try:
        qa.eval('result=str(bpy.ops.mixar.bubble_restore())')
        qa.wait("bool(drv.find(prop='mixie_chat_input'))", timeout=15)
        island_control = qa.step('island_idle_control', probe, qa, 'control', False)
        island = qa.step('island_moves', probe, qa, 'move', False)
        check_moves(island_control, island, 'island')
        raw_snap(qa, False, '01-island-after-moves.png')
        qa.cmd('snap', path=str(OUT / '02-main-window-after-moves.png'))

        # A size change must still refresh the island. Resized through the OS, as
        # an edge drag does: Blender tracks the new size and lays the island out
        # again, and the viewport behind it has nothing to redraw.
        width = settle(qa, False)[2]
        idle = quiet(qa)
        assert qa.eval(f'GROW={GROW}\n' + RESIZE) == width, 'no OS window matches the island'
        deadline = time.monotonic() + 10
        while True:
            grown = qa.eval('PILL=False\n' + LAYOUT)
            if grown[0] > width and fills_window(grown):
                break
            assert time.monotonic() < deadline, (width, grown)
            time.sleep(0.05)
        settle(qa, False)
        raw_snap(qa, False, '02-island-resized.png')
        resized = qa.eval(f'result={DRAWS}') - idle
        assert resized <= 2, ('the resized island redrew the viewport', resized)
        qa.eval("bpy.app.driver_namespace.pop('qa_bubble_move_place')['grow'](0)")
        assert settle(qa, False)[2] == width

        # The expand button sizes the window and lays it out itself, without the
        # handler's refresh: the area must still fill the window.
        closed = qa.eval('PILL=False\n' + LAYOUT)
        qa.eval('result=str(bpy.ops.mixar.bubble_toggle_expand())')
        expanded = True
        settle(qa, False)
        opened = qa.eval('PILL=False\n' + LAYOUT)
        assert opened[1] > closed[1] and fills_window(opened), (closed, opened)
        raw_snap(qa, False, '03-island-expanded.png')
        qa.eval('result=str(bpy.ops.mixar.bubble_toggle_expand())')
        expanded = False
        assert settle(qa, False)[3] == closed[1], closed

        qa.eval('result=str(bpy.ops.mixar.bubble_minimise())')
        qa.wait("not drv.find(prop='mixie_chat_input')", timeout=10)
        pill_control = qa.step('pill_idle_control', probe, qa, 'control', True)
        pill = qa.step('pill_moves', probe, qa, 'move', True)
        check_moves(pill_control, pill, 'pill')
        assert fills_window(qa.eval('PILL=True\n' + LAYOUT))
        raw_snap(qa, True, '04-pill-after-moves.png')
        return {'passed': True, 'paid_requests': 0, 'steps_per_run': STEPS,
                'heavy_viewport_ms': HEAVY_MS, 'island_control': island_control,
                'island_moves': island, 'pill_control': pill_control, 'pill_moves': pill,
                'viewport_redraws_on_os_resize': resized,
                'island_layout': {'closed': closed, 'os_resized': grown, 'expanded': opened},
                'os_pointer_drag': 'manual check', 'steps': qa.log}
    finally:
        if expanded:
            qa.eval('result=str(bpy.ops.mixar.bubble_toggle_expand())')
        qa.eval('''
ns = bpy.app.driver_namespace
ns.pop('qa_bubble_move_place', None)
if ns.get('qa_bubble_move_handle'):
    bpy.types.SpaceView3D.draw_handler_remove(ns.pop('qa_bubble_move_handle'), 'WINDOW')
from mixar.modules.agent_bubble.ui.operators import hover_ops
if not bpy.app.timers.is_registered(hover_ops._hover_tick):
    bpy.app.timers.register(hover_ops._hover_tick, first_interval=0.5, persistent=True)
''')


if __name__ == '__main__':
    qa = QA()
    result = {'passed': False}
    try:
        result = run(qa)
    finally:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / 'verdict.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
