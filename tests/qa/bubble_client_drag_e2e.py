# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""The island's and pill's drag on macOS: the app's own event monitor moves the window.

QA_HARNESS=/path/to/harness MIXAR_QA_PORT=4777 python3 tests/qa/bubble_client_drag_e2e.py

Requires a fresh isolated app built from this checkout, on macOS, with event
simulation on (the harness default) and the app in front. The drag is started
by the real operator (``mixar.bubble_window_begin_drag``), which installs a
local ``NSEvent`` monitor (``Mixar_WindowBeginDrag``). The harness cannot hold
a hardware button or move the pointer, so the scenario:

* sets the "left button is held" state the drag reads
  (``Mixar_WindowDebugHoldLeftButton``);
* builds mouse events in the app (``CGEventCreateMouseEvent``, never posted to
  the system) and passes them to ``-[NSApplication sendEvent:]``, which is
  where AppKit runs local monitors;
* stands in for pointer travel by displacing the window: a drag step puts the
  window back at "pointer minus the grab offset", wherever the real pointer is.

It asserts, on AppKit's frames:

* a drag step moves the window to the pointer minus the grab offset;
* a mouse-up places the window by the position the release carries, not by
  where the pointer is when the event is handled, and ends the drag;
* a release this app never saw does not carry the window to the pointer on the
  next plain mouse move, and a new press ends such a drag;
* the island follows the same way and its status pill is seated afterwards.

That the gesture looks smooth under a hardware pointer needs a hand check. No
agent requests are made.
"""
import json
import os
from pathlib import Path
import sys
import time

_HARNESS = os.environ.get('QA_HARNESS')
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(_HARNESS) / 'scenarios' if _HARNESS else Path(__file__).resolve().parent))
from lib import QA  # noqa: E402
from bubble_drag_child_seat_e2e import GAP, NS, RAW, near, open_island  # noqa: E402

OUT = Path(os.environ.get('BUBBLE_CLIENT_DRAG_QA_OUT') or os.environ.get('QA_SCENARIO_OUT')
           or '/tmp/mixar-bubble-client-drag').resolve()

DOWN, UP, MOVED, DRAGGED = 1, 2, 5, 6  # kCGEventLeftMouseDown, ...Up, MouseMoved, LeftMouseDragged

# Runs inside the app after NS. Points, y up (AppKit), unless it says CG.
DRAG = r'''
_cg = ctypes.CDLL(ctypes.util.find_library('CoreGraphics'))
_cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
_cg.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, Point, ctypes.c_uint32]
_cf = ctypes.CDLL(ctypes.util.find_library('CoreFoundation'))
_cf.CFRelease.argtypes = [ctypes.c_void_p]

def pointer():
    at = msg(_objc.objc_getClass(b'NSEvent'), 'mouseLocation', Point)
    return [at.x, at.y]

def _primary_height():
    screens = msg(_objc.objc_getClass(b'NSScreen'), 'screens')
    first = msg(screens, 'objectAtIndex:', ctypes.c_void_p, (ctypes.c_ulong,), 0)
    return msg(first, 'frame', Rect).h

def send(kind, at=None):
    """Hand AppKit one mouse event carrying the position `at` (default: the pointer)."""
    x, y = at if at is not None else pointer()
    cg = _cg.CGEventCreateMouseEvent(None, kind, Point(x, _primary_height() - y), 0)
    event = msg(_objc.objc_getClass(b'NSEvent'), 'eventWithCGEvent:', ctypes.c_void_p,
                (ctypes.c_void_p,), cg)
    app = msg(_objc.objc_getClass(b'NSApplication'), 'sharedApplication')
    msg(app, 'sendEvent:', None, (ctypes.c_void_p,), event)
    _cf.CFRelease(cg)

def origin(which):
    frame = _windows()[which][1]
    return [frame.x, frame.y]

def header(pill):
    win = _bubble(pill)
    for area in win.screen.areas:
        if area.type == 'AGENT_BUBBLE':
            for region in area.regions:
                if region.type == 'HEADER':
                    return win, area, region
    return win, None, None

def aim(pill):
    """Put the simulated cursor on the window's header: begin_drag reads it."""
    win, area, region = header(pill)
    win.event_simulate(type='MOUSEMOVE', value='NOTHING',
                       x=region.x + region.width // 2, y=region.y + region.height // 2)

def begin(which, pill):
    """Start the drag through the real operator. The pointer is read on both sides."""
    win, area, region = header(pill)
    before = pointer()
    hold(1)
    with bpy.context.temp_override(window=win, area=area, region=region):
        status = sorted(bpy.ops.mixar.bubble_window_begin_drag())
    return {'status': status, 'pointer': before, 'pointer_after': pointer(), 'origin': origin(which)}

def step(which, kind, dx=0, dy=0, held=1, at=None):
    """Displace the window, set the button, send one event; report where the window is."""
    before = pointer()
    if dx or dy:
        move(which, dx, dy)
    displaced = origin(which)
    hold(held)
    send(kind, at)
    return {'pointer': before, 'pointer_after': pointer(), 'displaced': displaced,
            'origin': origin(which)}
'''

MINIMISED = "any(a.type == 'AGENT_BUBBLE' and not any(r.type == 'TOOLS' for r in a.regions)" \
            " for w in bpy.context.window_manager.windows for a in w.screen.areas)"


class Drag:
    def __init__(self, qa):
        self.qa = qa
        self.failures = []
        self.grab = None

    def run(self, code):
        return self.qa.eval(f'GAP={GAP}\n' + NS + DRAG + code)

    def check(self, ok, what, *detail):
        print(f"[scenario] {'OK ' if ok else 'FAIL'} {what}", flush=True)
        self.qa.log.append({'step': what, 'ok': bool(ok)})
        if not ok:
            self.failures.append([what, *detail])

    def settled(self, which, timeout=8.0):
        """The window's origin once it has held still for half a second."""
        deadline, last, since = time.monotonic() + timeout, None, time.monotonic()
        while time.monotonic() < deadline:
            now = self.run(f'result = origin({which!r})')
            if last is None or not near(now, last, 0.1):
                last, since = now, time.monotonic()
            elif time.monotonic() - since > 0.5:
                return now
            time.sleep(0.1)
        raise AssertionError(f'the {which} window never held still')

    def begin(self, which, pill):
        """Start a drag and keep its grab offset. Retried while the person at the machine moves the mouse."""
        for _ in range(20):
            self.settled(which)
            self.run(f'aim({pill!r})\nresult = True')
            time.sleep(0.2)
            got = self.run(f'result = begin({which!r}, {pill!r})')
            assert got['status'] == ['FINISHED'], ('begin_drag refused', got)
            if near(got['pointer'], got['pointer_after'], 0.01):
                self.grab = [got['pointer'][0] - got['origin'][0], got['pointer'][1] - got['origin'][1]]
                return got
            self.end(which)
            time.sleep(0.5)
        raise AssertionError('the pointer never held still: run this with hands off the mouse')

    def step(self, which, kind, **kw):
        """One event with a still pointer, so the expected place is known exactly."""
        args = ', '.join(f'{k}={v!r}' for k, v in kw.items())
        got = self.run(f'result = step({which!r}, {kind}{", " if args else ""}{args})')
        got['still'] = near(got['pointer'], got['pointer_after'], 0.01)
        got['at_pointer'] = near(got['origin'], [got['pointer_after'][0] - self.grab[0],
                                                 got['pointer_after'][1] - self.grab[1]], 1.0)
        got['stayed'] = near(got['origin'], got['displaced'], 0.6)
        return got

    def end(self, which):
        """Leave no monitor behind: a delivered mouse-up ends any drag."""
        self.run(f'hold(0)\nsend({UP})\nresult = True')

    def follows(self, which, name):
        for _ in range(20):
            got = self.step(which, DRAGGED, dx=50, dy=30)
            if got['still']:
                self.check(got['at_pointer'] and not got['stayed'],
                           f'a drag step moves the {name} to the pointer minus the grab offset',
                           self.grab, got)
                return got
            time.sleep(0.5)
        raise AssertionError('the pointer never held still: run this with hands off the mouse')

    def over(self, which, what):
        """A further drag event must not move the window: the monitor is gone."""
        got = self.step(which, DRAGGED, dx=20, dy=0)
        self.check(got['stayed'], what, got)
        self.run(f'move({which!r}, -20, 0)\nresult = True')
        return got


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    assert qa.eval("import os, sys\nresult = [os.environ.get('MIXAR_QA'), sys.platform]") == [
        '1', 'darwin'], 'needs the QA app on macOS'
    # The hover heartbeat polls the real pointer and can collapse the island.
    qa.eval("""
from mixar.modules.agent_bubble.ui.operators import hover_ops
if bpy.app.timers.is_registered(hover_ops._hover_tick):
    bpy.app.timers.unregister(hover_ops._hover_tick)
""")
    drag = Drag(qa)
    report = {}
    try:
        # The resting pill.
        open_island(qa)
        time.sleep(1.0)
        qa.eval('result=str(bpy.ops.mixar.bubble_minimise())')
        assert drag.run('result = hold(-1)'), 'this build has no Mixar_WindowDebugHoldLeftButton'
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not drag.run(
                "result = _windows()['pill'] is not None and _windows()['island'] is None"):
            time.sleep(0.2)
        report['pill_begin'] = drag.begin('pill', True)
        report['pill_step'] = drag.follows('pill', 'resting pill')

        # A delivered mouse-up: the release's own position decides, 70 pt left and 40 pt up
        # of where the pointer is when the event is handled.
        at = drag.run('result = pointer()')
        released = [at[0] - 70, at[1] + 40]
        up = drag.step('pill', UP, held=0, at=released)
        report['pill_release'] = up
        drag.check(near(up['origin'], [released[0] - drag.grab[0], released[1] - drag.grab[1]], 1.0),
                   'a mouse-up places the pill by the position the release carries',
                   released, drag.grab, up)
        report['pill_after_release'] = drag.over('pill', 'the mouse-up ends the drag')
        drag.run(f'PILL=True; PATH={str(OUT / "00-resting-pill.png")!r}\n' + RAW)

        # A release this app never saw: the next plain mouse move must not move the window.
        drag.begin('pill', True)
        missed = drag.step('pill', MOVED, dx=50, dy=30, held=0)
        report['pill_missed_release'] = missed
        drag.check(missed['stayed'],
                   'a mouse move with the button up leaves the pill where it is', missed)
        report['pill_after_missed_release'] = drag.over(
            'pill', 'a mouse move with the button up ends the drag')
        drag.end('pill')

        # The same, found by a new press (the app was not sent the moves in between).
        drag.begin('pill', True)
        drag.run('hold(0)\nresult = True')
        press = drag.step('pill', DOWN, held=1)
        report['pill_new_press'] = press
        report['pill_after_new_press'] = drag.over('pill', 'a new press ends a drag left open')
        drag.end('pill')

        # The open island, by its header; its status pill is seated afterwards.
        open_island(qa)
        time.sleep(1.0)
        report['island_begin'] = drag.begin('island', False)
        report['island_step'] = drag.follows('island', 'island')
        drag.end('island')
        deadline, seat = time.monotonic() + 3, None
        while time.monotonic() < deadline:
            seat = drag.run('result = read()')
            if seat and near(seat['pill_off_seat'], (0, 0)):
                break
            time.sleep(0.05)
        report['island_after_release'] = seat
        drag.check(bool(seat) and near(seat['pill_off_seat'], (0, 0)),
                   'the status pill is seated on the island after its drag', seat)

        # The windows as they stand on screen after their drags.
        drag.run(f'PILL=False; PATH={str(OUT / "01-island.png")!r}\n' + RAW)
        drag.run(f'PILL=True; PATH={str(OUT / "02-status-pill.png")!r}\n' + RAW)
        qa.cmd('snap', path=str(OUT / '03-main-window.png'))
        return {'passed': not drag.failures, 'failures': drag.failures, 'paid_requests': 0,
                'hardware_pointer_drag': 'manual check', **report, 'steps': qa.log}
    finally:
        try:
            drag.end('pill')
        finally:
            drag.run('result = hold(-1)')
            qa.eval("""
from mixar.modules.agent_bubble.ui.operators import hover_ops
if not bpy.app.timers.is_registered(hover_ops._hover_tick):
    bpy.app.timers.register(hover_ops._hover_tick, first_interval=0.5, persistent=True)
""")


if __name__ == '__main__':
    qa = QA()
    result = {'passed': False}
    try:
        result = run(qa)
    finally:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / 'verdict.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    sys.exit(0 if result.get('passed') else 1)
