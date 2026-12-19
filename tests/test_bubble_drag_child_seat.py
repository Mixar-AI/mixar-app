# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""A child window is not re-seated while its parent is being dragged (macOS).

A drag of the island, the pill or the main window is a Window Server drag: the
server moves the window and its child windows together, and this process hears
of each step late. The anchors' move observers re-seated the child from that
late frame, pulling it back to where the parent had been, so the status pill
trailed the island (and the island the main window) for the whole drag. A
parent move made while the left button is held is left to the server and
re-seated once on release. Live replay: tests/qa/bubble_drag_child_seat_e2e.py.
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
COCOA = (ROOT / 'src/intern/ghost/intern/GHOST_SystemCocoa.mm').read_text(encoding='utf-8')

ANCHORS = (
    'extern "C" void Mixar_WindowSetParent(void *child_handle, void *parent_handle)',
    'extern "C" void Mixar_WindowAnchorAtParentCentreBottom(',
    'extern "C" void Mixar_WindowAnchorAtParentOffset(',
    'extern "C" void Mixar_WindowSetParentPlain(void *child_handle, void *parent_handle)',
)


def _body(start_marker):
    start = COCOA.index(start_marker)
    return COCOA[start:COCOA.index('\nextern "C" ', start + 1)]


def _helper(name):
    start = COCOA.index(f'static {name}')
    return COCOA[start:COCOA.index('\n}\n', start)]


def test_a_drag_is_a_parent_move_with_the_left_button_held():
    body = _helper('bool mixar_parent_move_is_drag(')
    # The first seat is applied with no notification, and a resize is never a drag.
    assert 'note != nil' in body
    assert 'isEqualToString:NSWindowDidMoveNotification' in body
    assert 'mixar_left_button_held()' in body
    held = _helper('bool mixar_left_button_held(')
    assert '[NSEvent pressedMouseButtons] & 1' in held


def test_every_anchor_puts_a_dragged_move_off_until_release():
    for marker in ANCHORS:
        body = _body(marker)
        reposition = body[body.index('void (^reposition)(NSNotification *)'):]
        reposition = reposition[:reposition.index('};')]
        drag = reposition.index('mixar_parent_move_is_drag(note)')
        # The drag check returns before the immediate re-seat; one poll per drag.
        assert drag < reposition.rindex('apply_reposition();'), marker
        assert re.search(
            r'if \(!settle_pending\) \{\s*settle_pending = YES;\s*'
            r'mixar_run_after_left_button_release\(settle_after_drag\);\s*\}\s*return;',
            reposition[drag:]), marker
        # A live resize still re-seats on the next main-queue turn, as before.
        assert reposition.index('[parent inLiveResize]') < drag, marker


def test_the_release_re_seats_only_a_live_anchor():
    for marker in ANCHORS:
        body = _body(marker)
        settle = body[body.index('void (^settle_after_drag)(void)'):]
        settle = settle[:settle.index('};')]
        assert 'settle_pending = NO;' in settle, marker
        assert re.search(r'if \(mixar_parent_anchor_is_live\(child, anchor_serial\)\) \{\s*'
                         r'apply_reposition\(\);', settle), marker
        assert 'const uint64_t anchor_serial = ++s_mixar_parent_anchor_serial;' in body, marker
        assert re.search(r'mixar_store_parent_observers_for_child\(\s*child, @\[[^\]]*\], '
                         r'anchor_serial\);', body), marker


def test_replacing_an_anchor_retires_its_serial():
    clear = _helper('void mixar_clear_parent_observers_for_child(')
    assert '[s_mixar_parent_anchor_serial_by_child removeObjectForKey:key];' in clear
    # Before the early return for a child that holds no observer tokens.
    assert clear.index('removeObjectForKey:key') < clear.index('if (tokens == nil)')


def test_the_release_poll_stops_when_the_button_is_up():
    poll = _helper('void mixar_run_after_left_button_release(')
    assert 'dispatch_after(' in poll
    held = poll.index('if (mixar_left_button_held())')
    again = poll.index('mixar_run_after_left_button_release(waiting);', held)
    run = poll.index('waiting();', again)
    assert held < again < run
    # Manual reference counting: the copy made for the wait is released.
    assert '[block copy]' in poll and '[waiting release];' in poll


def test_the_island_keeps_the_offset_it_was_last_moved_to():
    """The offset taken at attach time put a dragged island back in its old seat
    on the main window's next move."""
    body = _body(ANCHORS[3])
    adopt = body[body.index('void (^adopt_child_move)(NSNotification *)'):]
    adopt = adopt[:adopt.index('};')]
    # A child move that follows a parent move is AppKit carrying the child along.
    guard = adopt.index('if (!NSEqualPoints(pf.origin, last_parent_origin))')
    assert guard < adopt.index('dx = cf.origin.x - pf.origin.x;')
    assert 'dy = cf.origin.y - pf.origin.y;' in adopt
    assert re.search(r'addObserverForName:NSWindowDidMoveNotification\s+object:child\s+'
                     r'queue:\[NSOperationQueue mainQueue\]\s+usingBlock:adopt_child_move\]', body)
    assert 'child_move_token ], anchor_serial);' in body
    apply = body[body.index('void (^apply_reposition)(void)'):body.index('void (^adopt_child_move)')]
    assert apply.index('last_parent_origin = pf.origin;') < apply.index('[child setFrameOrigin:')
