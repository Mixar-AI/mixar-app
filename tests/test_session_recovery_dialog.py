# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The startup restore dialog's Start fresh closes the dialog (#2047).

``invoke_props_dialog`` keeps its block open (BLOCK_KEEP_OPEN): a plain
operator button inside it ran the discard and left the dialog up, redrawn
empty as "Nothing to restore". Start fresh is a ``template_popup_confirm``
button, which closes the pop-up and then runs the operator. ``bpy`` is a
MagicMock here, so ``draw()`` is lifted out of the source and run against a
recording layout.
"""

import ast
import textwrap
from pathlib import Path

import pytest

BOOT = Path("src/scripts/mixar/bootstrap/session_recovery_module.py")


def _prompt_draw():
    tree = ast.parse(BOOT.read_text())
    cls = next(n for n in tree.body
               if isinstance(n, ast.ClassDef) and n.name == "MIXAR_OT_crashed_session_prompt")
    fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "draw")
    namespace = {}
    exec(compile(textwrap.dedent(ast.get_source_segment(BOOT.read_text(), fn)), str(BOOT), "exec"),
         namespace)
    return namespace["draw"]


class _Props:
    surface = None


class _Layout:
    def __init__(self, calls):
        self.calls = calls

    def column(self, *a, **k):
        self.calls.append(("column",))
        return self

    def separator(self, *a, **k):
        self.calls.append(("separator",))

    def label(self, *, text="", **k):
        self.calls.append(("label", text))

    def operator(self, idname, **k):
        self.calls.append(("operator", idname, k))
        return _Props()

    def template_popup_confirm(self, idname, **k):
        props = _Props()
        self.calls.append(("template_popup_confirm", idname, k, props))
        return props


class _Op:
    def __init__(self):
        self.calls = []
        self.layout = _Layout(self.calls)


@pytest.fixture
def runtime(monkeypatch):
    from mixar.modules.session_recovery import runtime as rt
    return rt


def test_start_fresh_closes_the_dialog_and_keeps_restore_and_cancel(runtime, monkeypatch):
    offer = {"session": "s1", "target": {"at": 0}}
    monkeypatch.setattr(runtime, "current_offer", lambda: offer)
    monkeypatch.setattr(runtime, "describe", lambda o: {"title": "T", "detail": "Untitled · 10:00"})
    op = _Op()
    _prompt_draw()(op, None)

    # Nothing in the dialog may run the discard as a plain operator button:
    # the dialog would stay open over the discarded offer.
    assert not [c for c in op.calls if c[0] == "operator"], op.calls
    confirms = [c for c in op.calls if c[0] == "template_popup_confirm"]
    assert len(confirms) == 1, op.calls
    _, idname, kwargs, props = confirms[0]
    assert idname == "mixar.discard_crashed_session"
    assert kwargs["text"] == "Start fresh instead"
    # No second (cancel) button, and not the active default: an active-default
    # button in the block drops the dialog's own Restore / Cancel row.
    assert kwargs["cancel_text"] == ""
    assert kwargs["cancel_default"] is True
    assert props.surface == 'DIALOG'


def test_no_offer_draws_nothing(runtime, monkeypatch):
    monkeypatch.setattr(runtime, "current_offer", lambda: None)
    op = _Op()
    _prompt_draw()(op, None)
    assert op.calls == []
