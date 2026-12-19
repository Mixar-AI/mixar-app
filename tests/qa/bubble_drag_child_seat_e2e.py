# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""A dragged window's children are left to the OS, and the island keeps its place (macOS).

QA_HARNESS=/path/to/harness MIXAR_QA_PORT=4777 python3 tests/qa/bubble_drag_child_seat_e2e.py

Requires a fresh isolated app built from this checkout, on macOS: the anchors
are native AppKit code. The status pill is a child window of the open island,
and the island and the resting pill are child windows of the main window. A
drag of any of them is a Window Server drag, which moves a window and its
children together while the app hears of each step late. The anchors used to
re-seat the child from that late frame on every step, which pulled it back to
where its parent had been: the pill trailed the island, and the island the main
window, for the whole drag.

The harness cannot hold a hardware button, so the scenario sets the anchors'
own "left button is held" state (``Mixar_WindowDebugHoldLeftButton``) and moves
the windows through AppKit. It asserts, on AppKit's frames:

* while the button is held, an island move does not re-seat the status pill
  (shown with a pill displaced on purpose), and the release re-seats it;
* a move with the button up still re-seats at once;
* a resize re-seats at once even while the button is held;
* an island that was moved on its own keeps that place when the main window
  moves, with the button up and held; it used to jump back to its old seat.

The pointer drag itself needs a hand check: drag the island by its header, fast,
and watch that the status pill stays on its corner. No agent requests are made.
"""
import json
import os
from pathlib import Path
import sys
import time

_HARNESS = os.environ.get('QA_HARNESS')
sys.path.insert(0, str(Path(_HARNESS) / 'scenarios' if _HARNESS else Path(__file__).resolve().parent))
from lib import QA  # noqa: E402

OUT = Path(os.environ.get('BUBBLE_SEAT_QA_OUT') or os.environ.get('QA_SCENARIO_OUT')
           or '/tmp/mixar-bubble-seat').resolve()
GAP = 6  # AGENT_BUBBLE_PILL_GAP: the status pill sits this far above the island's top.

# Runs inside the app. Frames are AppKit's: points, y up.
NS = r'''
import ctypes, ctypes.util, platform
_objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library('objc'))
_objc.objc_getClass.restype = ctypes.c_void_p
_objc.objc_getClass.argtypes = [ctypes.c_char_p]
_objc.sel_registerName.restype = ctypes.c_void_p
_objc.sel_registerName.argtypes = [ctypes.c_char_p]
class Rect(ctypes.Structure):
    _fields_ = [(n, ctypes.c_double) for n in 'xywh']
class Point(ctypes.Structure):
    _fields_ = [(n, ctypes.c_double) for n in 'xy']
def msg(obj, name, restype=ctypes.c_void_p, argtypes=(), *args):
    # Intel returns a struct this size through objc_msgSend_stret.
    send = (_objc.objc_msgSend_stret if restype is Rect and platform.machine() == 'x86_64'
            else _objc.objc_msgSend)
    fn = ctypes.cast(send, ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes))
    return fn(obj, _objc.sel_registerName(name.encode()), *args)

def _bubble(pill):
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'AGENT_BUBBLE' and (
                    not any(r.type == 'TOOLS' for r in area.regions)) == pill:
                return win
    return None

def _windows():
    """host (the largest visible window), island, status pill: (NSWindow, frame) each."""
    app = msg(_objc.objc_getClass(b'NSApplication'), 'sharedApplication')
    listed = msg(app, 'windows')
    seen = []
    for i in range(msg(listed, 'count', ctypes.c_ulong)):
        ns = msg(listed, 'objectAtIndex:', ctypes.c_void_p, (ctypes.c_ulong,), i)
        if msg(ns, 'isVisible', ctypes.c_bool):
            seen.append((ns, msg(ns, 'frame', Rect)))
    def like(win):
        return next((w for w in seen if win is not None and abs(w[1].w - win.width) < 1.5
                     and abs(w[1].h - win.height) < 1.5), None)
    return {'host': max(seen, key=lambda w: w[1].w * w[1].h),
            'island': like(_bubble(False)), 'pill': like(_bubble(True))}

def read():
    w = _windows()
    if not (w['island'] and w['pill']):
        return None
    host, island, pill = w['host'][1], w['island'][1], w['pill'][1]
    return {'island': [round(island.x, 1), round(island.y, 1), round(island.w, 1), round(island.h, 1)],
            # The status pill's distance from its seat on the island's top-left corner.
            'pill_off_seat': [round(pill.x - island.x, 1),
                              round(pill.y - (island.y + island.h + GAP), 1)],
            'island_in_host': [round(island.x - host.x, 1), round(island.y - host.y, 1)]}

def move(which, dx, dy):
    ns, frame = _windows()[which]
    msg(ns, 'setFrameOrigin:', None, (Point,), Point(frame.x + dx, frame.y + dy))

def grow(which, dh):
    ns, frame = _windows()[which]
    msg(ns, 'setFrame:display:', None, (Rect, ctypes.c_bool),
        Rect(frame.x, frame.y, frame.w, frame.h + dh), True)

def hold(state):
    """1 holds the left button for the anchors, 0 releases it, -1 asks the hardware again."""
    fn = getattr(ctypes.CDLL(None), 'Mixar_WindowDebugHoldLeftButton', None)
    if fn is None:
        return False
    fn.argtypes = [ctypes.c_int]
    fn.restype = None
    fn(state)
    return True
'''

# The window as it stands on screen: the harness's `snap` redraws every area first.
RAW = r'''
with bpy.context.temp_override(window=_bubble(PILL)):
    bpy.ops.screen.screenshot(filepath=PATH)
result = PATH
'''


def near(a, b, tol=0.6):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


class Seat:
    def __init__(self, qa):
        self.qa = qa
        self.failures = []

    def run(self, code):
        return self.qa.eval(f'GAP={GAP}\n' + NS + code)

    def read(self):
        return self.run('result = read()')

    def do(self, call):
        self.run(call + '\nresult = True')

    def hold(self, state):
        return self.run(f'result = hold({state})')

    def check(self, ok, what, *detail):
        """Record a failed check and go on, so one run reports every broken rule."""
        print(f"[scenario] {'OK ' if ok else 'FAIL'} {what}", flush=True)
        self.qa.log.append({'step': what, 'ok': bool(ok)})
        if not ok:
            self.failures.append([what, *detail])

    def until(self, ok, timeout=3.0):
        """Poll until `ok(state)`: the last state read, and whether it got there."""
        deadline, state = time.monotonic() + timeout, None
        while time.monotonic() < deadline:
            state = self.read()
            if state is not None and ok(state):
                return state, True
            time.sleep(0.05)
        return state, False

    def after(self, seconds):
        """The state once the main loop has had `seconds` to do what it will."""
        time.sleep(seconds)
        return self.read()


def open_island(qa):
    """A freshly started app may not have its bubble windows yet: ask until it opens."""
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        qa.eval('result=str(bpy.ops.mixar.bubble_restore())')
        try:
            return qa.wait("bool(drv.find(prop='mixie_chat_input'))", timeout=5)
        except Exception:  # noqa: BLE001 - the harness's own timeout error
            continue
    raise AssertionError('the island did not open')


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
    seat = Seat(qa)
    seated = lambda s: near(s['pill_off_seat'], (0, 0))  # noqa: E731
    try:
        open_island(qa)
        start, ok = seat.until(seated, 20.0)
        assert ok, ('the status pill is not seated on the open island', start)
        time.sleep(1.0)  # the island's rise
        start = seat.read()

        # 1. Held: the island moves, and the pill is left where the OS has it.
        seat.do('move("pill", 30, 0)')
        _, ok = seat.until(lambda s: near(s['pill_off_seat'], (30, 0)))
        assert ok, 'the pill did not take the test offset'
        hook = seat.hold(1)
        seat.do('move("island", 40, 0)')
        held = seat.after(0.5)
        assert near(held['island'][:2], (start['island'][0] + 40, start['island'][1])), held
        seat.check(near(held['pill_off_seat'], (30, 0)),
                   'a held island move leaves the status pill to the OS', hook, held)
        seat.hold(0)
        released, ok = seat.until(seated)
        seat.check(ok, 'the release re-seats the status pill', released)

        # 2. Button up: a move re-seats at once, as it always has.
        seat.do('move("pill", 30, 0)')
        seat.do('move("island", -40, 0)')
        plain, ok = seat.until(seated)
        seat.check(ok, 'a move with the button up re-seats the status pill', plain)

        # 3. Held: a resize still re-seats, since a child follows its parent's origin only.
        seat.hold(1)
        seat.do('grow("island", 40)')
        grown, ok = seat.until(lambda s: s['island'][3] > start['island'][3] + 30 and seated(s))
        seat.check(ok, 'a held resize re-seats the status pill on the new top', grown)
        seat.do('grow("island", -40)')
        seat.hold(0)
        back, ok = seat.until(lambda s: near(s['island'][2:], start['island'][2:]) and seated(s))
        assert ok, ('the island did not return to its size', back)

        # 4. The island keeps the place it was moved to when the main window moves.
        place = [start['island_in_host'][0] + 60, start['island_in_host'][1] + 20]
        seat.do('move("island", 60, 20)')
        moved, ok = seat.until(lambda s: near(s['island_in_host'], place))
        assert ok, ('the island did not move', moved)
        seat.do('move("host", 10, 0)')
        followed = seat.after(0.5)
        seat.check(near(followed['island_in_host'], place) and seated(followed),
                   'the island keeps the place it was moved to when the main window moves',
                   place, followed)
        seat.do('move("island", %r, %r)' % (place[0] - followed['island_in_host'][0],
                                            place[1] - followed['island_in_host'][1]))
        seat.hold(1)
        seat.do('move("host", -10, 0)')
        riding = seat.after(0.5)
        seat.check(near(riding['island_in_host'], place),
                   'the island rides a held main-window move', place, riding)
        seat.hold(0)
        settled = seat.after(0.5)
        seat.check(near(settled['island_in_host'], place) and seated(settled),
                   'the release leaves the island in its place', place, settled)

        seat.run(f'PILL=False; PATH={str(OUT / "01-island.png")!r}\n' + RAW)
        seat.run(f'PILL=True; PATH={str(OUT / "02-status-pill.png")!r}\n' + RAW)
        qa.cmd('snap', path=str(OUT / '03-main-window.png'))
        return {'passed': not seat.failures, 'failures': seat.failures, 'paid_requests': 0,
                'hold_hook': hook, 'start': start, 'held_island_move': held, 'release': released,
                'plain_move': plain, 'held_resize': grown, 'island_placed_in_host': place,
                'after_host_move': followed, 'held_host_move': riding,
                'after_host_release': settled, 'os_pointer_drag': 'manual check',
                'steps': qa.log}
    finally:
        seat.hold(-1)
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
