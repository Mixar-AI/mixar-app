# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Escape while Sketch is armed finishes Sketch, never aborts the chat.

The Agent Chat region keymap (Escape -> mixie_chat.abort_session) runs before
the Window keymap holding mixar.scribble_done, and abort polls True in IDLE
whenever the scene has a session id. So abort must step aside (PASS_THROUGH)
for an Escape press while Sketch is armed, and only then.
"""

import ast
import pathlib
from types import SimpleNamespace

import pytest

from mixar.modules.scribble_mark.core import scribble_mode
from mixar.modules.space_mixie_chat.core import sketch_escape

ROOT = pathlib.Path(__file__).resolve().parents[2] / "src" / "scripts" / "mixar" / "modules"
SESSION_OPS = ROOT / "space_mixie_chat" / "ui" / "operators" / "session_ops.py"


def _event(type_="ESC", value="PRESS"):
    return SimpleNamespace(type=type_, value=value)


def _context(armed):
    return SimpleNamespace(window_manager=SimpleNamespace(mixar_feedback_armed=armed))


@pytest.fixture
def armed_state(monkeypatch):
    monkeypatch.setattr(scribble_mode, "is_armed",
                        lambda wm: bool(getattr(wm, "mixar_feedback_armed", False)))


def test_escape_press_while_armed_belongs_to_sketch(armed_state):
    assert sketch_escape.escape_belongs_to_sketch(_context(True), _event()) is True


@pytest.mark.parametrize("event", [_event("ESC", "RELEASE"), _event("LEFTMOUSE", "PRESS"),
                                   _event("RET", "PRESS")])
def test_other_events_stay_with_abort(armed_state, event):
    assert sketch_escape.escape_belongs_to_sketch(_context(True), event) is False


def test_escape_when_not_armed_stays_with_abort(armed_state):
    assert sketch_escape.escape_belongs_to_sketch(_context(False), _event()) is False


def test_a_failed_sketch_lookup_never_blocks_stop(monkeypatch):
    def boom(_wm):
        raise RuntimeError("no scribble module")
    monkeypatch.setattr(scribble_mode, "is_armed", boom)
    assert sketch_escape.escape_belongs_to_sketch(_context(True), _event()) is False
    assert sketch_escape.escape_belongs_to_sketch(SimpleNamespace(), _event()) is False


def _abort_class():
    text = SESSION_OPS.read_text(encoding="utf-8")
    tree = ast.parse(text)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
               and n.name == "MIXIE_CHAT_OT_abort_session")
    return text, cls


def test_abort_invoke_passes_escape_through_while_sketch_is_armed():
    text, cls = _abort_class()
    invoke = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "invoke")
    first = invoke.body[0]
    # The Sketch check comes first and passes the event on.
    assert isinstance(first, ast.If)
    assert "escape_belongs_to_sketch(context, event)" in ast.get_source_segment(text, first.test)
    assert "{'PASS_THROUGH'}" in ast.get_source_segment(text, first)
    # Otherwise it is exactly the old behaviour: run the abort.
    tail = ast.get_source_segment(text, invoke.body[-1])
    assert tail == "return self.execute(context)"
    assert "from ...core.sketch_escape import escape_belongs_to_sketch" in text


def test_abort_poll_is_unchanged_for_busy_awaiting_and_idle_with_session():
    text, cls = _abort_class()
    poll = ast.get_source_segment(
        text, next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "poll"))
    assert "SessionState.BUSY, SessionState.AWAITING_INPUT" in poll
    assert "return bool(session.get_session_id(scene))" in poll
    assert "scribble" not in poll


INK_EVENTS = (pathlib.Path(__file__).resolve().parents[2] / "src" / "source" / "blender"
              / "editors" / "space_mixie_chat" / "mixie_chat_ink_events.cc")


def _handler(text, signature):
    body = text[text.index(signature):]
    return body[:body.index("\n}\n")]


@pytest.mark.parametrize("signature", [
    "int mixie_chat_ink_header_ui_handler(",
    "static int mixie_chat_ink_footer_ui_handler(",
])
def test_escape_over_the_pad_header_and_footer_closes_handwriting(signature):
    """With Handwriting open, Escape over the pad's header or composer closes
    Handwriting as over the pad body. Passed on, it reached the Window
    keymap's mixar.scribble_done and ended Sketch instead."""
    body = _handler(INK_EVENTS.read_text(encoding="utf-8"), signature)
    esc = body.index("event->type == EVT_ESCKEY && event->val == KM_PRESS")
    # Only while the canvas is open, and before any stroke or click routing.
    assert body.index("rt->ink_overlay_active") < esc
    assert esc < body.index("mixie_chat_ink_stroke_extend(")
    after = body[esc:esc + 400]
    assert "ink_flush_and_close(C, rt);" in after
    assert after.index("ink_flush_and_close(C, rt);") < after.index("return WM_UI_HANDLER_BREAK;")


BUBBLE_CLOSE = ROOT / "agent_bubble" / "ui" / "operators" / "bubble_close_op.py"


def test_bubble_close_passes_escape_through_while_sketch_is_armed():
    """mixar.bubble_close (Escape -> minimise) shares the Window keymap with
    mixar.scribble_done; whichever registered first won. Over the pill its
    minimise returns CANCELLED, which still ends the keymap, so Sketch stayed
    armed. It steps aside exactly like abort_session."""
    text = BUBBLE_CLOSE.read_text(encoding="utf-8")
    tree = ast.parse(text)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
               and n.name == "MIXAR_OT_bubble_close")
    invoke = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "invoke")
    checks = [n for n in invoke.body if isinstance(n, ast.If)]
    assert checks, "invoke must check for a Sketch Escape first"
    assert "escape_belongs_to_sketch(context, event)" in ast.get_source_segment(text, checks[0].test)
    assert "{'PASS_THROUGH'}" in ast.get_source_segment(text, checks[0])
    assert ast.get_source_segment(text, invoke.body[-1]) == "return self.execute(context)"
