# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The island and pill drag on macOS is moved by the app on every drag event.

A Window Server drag (``performWindowDragWithEvent:``) moved these windows only
about every 100 ms in a hand drag; see docs/modules/agent-bubble.md. The running
app is covered by ``tests/qa/bubble_client_drag_e2e.py``, which drives the
monitor with events built in the app.
"""

import re
from pathlib import Path

COCOA = Path(__file__).resolve().parents[1] / "src/intern/ghost/intern/GHOST_SystemCocoa.mm"


def _code():
    """The source without comments."""
    return re.sub(r"/\*.*?\*/", "", COCOA.read_text(), flags=re.S)


def _function(signature):
    source = _code()
    start = source.index(signature)
    return source[start:source.index("\n}\n", start)]


def _begin_drag_body():
    return _function('extern "C" void Mixar_WindowBeginDrag(void *window_handle)')


def test_begin_drag_does_not_hand_the_drag_to_the_window_server():
    assert "performWindowDragWithEvent" not in _begin_drag_body()


def test_begin_drag_moves_the_window_on_each_drag_event():
    body = _begin_drag_body()
    assert "addLocalMonitorForEventsMatchingMask" in body
    assert "NSEventMaskLeftMouseDragged" in body
    assert "mixar_drag_window_to(dragged, [NSEvent mouseLocation], grab);" in body


def test_drag_keeps_the_grab_offset():
    body = _begin_drag_body()
    assert re.search(r"press\.x - origin\.x", body)
    helper = _function("static void mixar_drag_window_to(")
    assert "pointer.x - grab.x" in helper and "setFrameOrigin:" in helper


def _branches():
    """The monitor's handler as (condition, body) pairs, in order."""
    body = _begin_drag_body()
    handler = body[body.index("handler:^NSEvent *(NSEvent *event) {"):]
    found = re.findall(r"(?:else )?if \((.*?)\) \{(.*?)\n\s*\}", handler, re.S)
    return [(cond.strip(), re.sub(r"\s+", " ", code).strip()) for cond, code in found]


def test_only_a_held_button_or_the_release_itself_moves_the_window():
    branches = _branches()
    writes = [cond for cond, code in branches if "mixar_drag_window_to" in code]
    assert writes == ["event.type == NSEventTypeLeftMouseUp", "mixar_left_button_held()"]


def test_the_release_uses_the_position_the_event_carries_and_ends_the_drag():
    code = dict(_branches())["event.type == NSEventTypeLeftMouseUp"]
    assert "mixar_event_screen_point(event)" in code
    assert "[NSEvent mouseLocation]" not in code
    assert code.rstrip().endswith("mixar_end_window_drag();")
    point = _function("static NSPoint mixar_event_screen_point(")
    assert "CGEventGetLocation" in point and "locationInWindow" not in point


def test_a_missed_release_ends_the_drag_without_moving_the_window():
    """A plain mouse move or a new press with the button up ends the drag, and no
    branch before the held-button one writes on such an event."""
    branches = _branches()
    order = [cond for cond, _ in branches]
    held = order.index("mixar_left_button_held()")
    assert order.index("event.type == NSEventTypeLeftMouseDown") < held
    assert order.index("event.type == NSEventTypeMouseMoved") > held
    for cond in ("event.type == NSEventTypeLeftMouseDown", "event.type == NSEventTypeMouseMoved"):
        assert dict(branches)[cond] == "mixar_end_window_drag();", cond
    assert "NSEventMaskLeftMouseDown" in _begin_drag_body()
    assert "NSEventMaskMouseMoved" in _begin_drag_body()


def test_ending_the_drag_never_frees_the_running_handler():
    end = _function("static void mixar_end_window_drag()")
    assert "[s_mixar_drag_monitor autorelease];" in end
    assert "[s_mixar_drag_monitor release]" not in end
