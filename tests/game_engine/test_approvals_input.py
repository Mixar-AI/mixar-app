# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A publish is approved by a real press, never by an injected one.

The real ``ownership`` module (the MCP lane's own bookkeeping) runs on a model
of ``wm_ui_control.cc``; the last test holds the model to that source."""

import re
import sys
import types
from pathlib import Path

import pytest

from mixar.modules.common.ui_control.core import ownership
from mixar.modules.game_engine.core import approvals, publish_state

REPO = Path(__file__).parents[2]


class Native:
    """Owner, generation and pending events, as the C++ keeps them."""

    def __init__(self):
        self.owner, self.generation, self.pending, self.modals = "", 1, 0, 0

    def mixar_ui_begin(self, owner):
        self.owner = owner
        return True

    def mixar_ui_end(self, owner):
        if owner == self.owner:
            self.revoke()

    def revoke(self):
        self.owner = ""
        self.generation += 1

    expire = revoke

    def press(self):
        """The user's mouse button or key."""
        self.revoke()  # with nobody in control the count goes up all the same

    def wm(self):
        window = types.SimpleNamespace(as_pointer=lambda: 10, mixar_ui_modal_count=lambda: self.modals)
        return types.SimpleNamespace(
            windows=[window], mixar_ui_begin=self.mixar_ui_begin, mixar_ui_end=self.mixar_ui_end,
            mixar_ui_generation=lambda: self.generation, mixar_ui_pending=lambda: self.pending)


@pytest.fixture
def app(monkeypatch):
    native = Native()
    native.bpy = types.SimpleNamespace(app=types.SimpleNamespace(background=False, use_event_simulate=False),
                                       context=types.SimpleNamespace(window_manager=native.wm()))
    monkeypatch.setitem(sys.modules, "bpy", native.bpy)
    monkeypatch.setattr(ownership, "bpy", native.bpy)
    monkeypatch.setattr(ownership, "available", lambda: None)
    monkeypatch.setattr(ownership.observe, "main_window", lambda: types.SimpleNamespace(
        scene=types.SimpleNamespace(as_pointer=lambda: 20)))
    ownership.reset_after_load()
    native.store = publish_state.PublishStore()
    monkeypatch.setattr(approvals, "store", native.store)
    native.asked = native.store.request("Canyon Run", 1, 0)
    yield native
    ownership.reset_after_load()


def opens(app):
    approvals.check_user()
    return approvals.mark_input()


def approves(app, opened):
    return approvals.approve(app.asked.publish_id, opened) is not None


def refuses(app, opened):
    with pytest.raises(approvals.NotTheUser, match="Another app"):
        approvals.approve(app.asked.publish_id, opened)
    assert app.store.waiting() == app.asked, "the question stays for the user"
    return True


def test_the_users_press_approves(app):
    opened = opens(app)
    app.press()
    assert approves(app, opened)


def test_nothing_was_pressed(app):
    """The button's code, run by a callback instead of a click."""
    assert refuses(app, opens(app))


def test_the_mcp_lane_holds_the_input(app):
    ownership.begin("client")
    with pytest.raises(approvals.NotTheUser):
        opens(app)
    ownership.release("client")
    opened = opens(app)
    ownership.begin("client")
    assert refuses(app, opened)


def test_an_injected_event_is_still_being_handled(app):
    """Also when Python's own record of the owner was cleared under it."""
    opened = opens(app)
    app.press()
    app.pending = 1
    assert refuses(app, opened)
    ownership.forget()
    assert refuses(app, opened)
    app.pending = 0
    assert approves(app, opened)


@pytest.mark.parametrize("ends", [
    lambda app: ownership.release("client"), lambda app: app.expire(), lambda app: app.press(),
    lambda app: (app.expire(), ownership.forget()), lambda app: (ownership.forget(), app.press()),
], ids=["released", "expired", "taken over", "forgotten", "forgotten, then pressed"])
def test_the_mcp_lane_let_go_before_the_button_ran(app, ends):
    """The end of a session counts up like a press does, and a button may run a
    moment after its press: a dialog that saw a session cannot approve."""
    opened = opens(app)
    ownership.begin("client")
    ends(app)
    assert not ownership.active() and refuses(app, opened)
    again = opens(app)
    app.press()
    assert approves(app, again), "the user opens it again and presses"


def test_an_earlier_session_does_not_matter(app):
    ownership.begin("client")
    ownership.release("client")
    opened = opens(app)
    app.press()
    assert approves(app, opened)


def test_the_test_harness_can_press_it(app):
    """--enable-event-simulate replaces real input, which then counts nothing.
    A script can only switch it off, and the rest still holds."""
    app.bpy.app.use_event_simulate = True
    opened = opens(app)
    app.pending = 1
    assert refuses(app, opened)
    app.pending = 0
    assert approves(app, opened)


@pytest.mark.parametrize("missing", ["mixar_ui_generation", "mixar_ui_pending"])
def test_an_unknown_input_state_is_not_the_user(app, missing):
    opened = opens(app)
    app.press()
    delattr(app.bpy.context.window_manager, missing)
    assert refuses(app, opened)
    with pytest.raises(approvals.NotTheUser):
        opens(app)


def test_an_approval_needs_the_dialog(app):
    app.press()
    for opened in (None, (0, None), True):
        assert refuses(app, opened)


def test_the_app_counts_input_the_way_the_model_does():
    native = (REPO / "src/source/blender/windowmanager/intern/wm_ui_control.cc").read_text(encoding="utf-8")
    events = (REPO / "src/source/blender/windowmanager/intern/wm_event_system.cc").read_text(encoding="utf-8")

    def body(name):
        return re.search(rf"\b{name}\([^)]*\)\n{{\n(.*?)\n}}", native, re.S).group(1)

    count_up = "generation = generation == INT32_MAX ? 1 : generation + 1;"
    assert count_up in body("revoke"), "the end of a session"
    human = body("Mixar_ui_control_human_input")
    assert count_up in human and "revoke(wm);" in human, "every real press"
    injected = body("Mixar_ui_control_input")
    assert "pending[queued] = generation;" in injected and count_up not in injected
    assert "return int(pending.size());" in body("Mixar_ui_control_pending")
    real = events[events.index("void wm_event_add_ghostevent("):][:700]
    assert "G.f & G_FLAG_EVENT_SIMULATE" in real
    assert real.index("return;") < real.index("Mixar_ui_control_human_input(wm);")
    for event in ("GHOST_kEventButtonDown", "GHOST_kEventKeyDown"):
        assert event in real
