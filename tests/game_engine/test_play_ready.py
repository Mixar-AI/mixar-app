# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Play game button: when Mixie's work on a scene ends with a good game, it is
offered once in that scene's chat and in a toast, and plays that scene's game.
The session, the build, the notice and the toast store are the real ones."""

import contextlib
import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import game_fakes as fakes
import pytest
from test_game_agent_api import drivable, game  # noqa: F401 - fixture

from mixar.modules.common.notifications.store import get_notification_store
from mixar.modules.game_engine.core import agent_api, api_preview, build, play_ready, publish_toasts
from mixar.modules.mcp_bridge.core import lease
from mixar.modules.space_mixie_chat.constants import LOCAL_NOTICE_PREFIX, SessionState, is_agent_reply
from mixar.modules.space_mixie_chat.core import animation_manager, chat_history, game_notice, message_helpers
from mixar.modules.space_mixie_chat.core.queue_processor import EventProcessor
from mixar.modules.space_mixie_chat.core.session import SessionManager

CHAT_OPS = Path(game_notice.__file__).parents[1] / "ui" / "operators"
BUSY, IDLE, ASKING = SessionState.BUSY, SessionState.IDLE, SessionState.AWAITING_INPUT


class Items(list):
    def __init__(self, make):
        super().__init__()
        self.make = make

    def add(self):
        self.append(self.make())
        return self[-1]

    def remove(self, index):
        del self[index]


def message():
    return types.SimpleNamespace(sender="", text="", content="", bubble_id="", input_type="", feedback_visible=False,
                                 loader_visible=False, action_items=Items(lambda: types.SimpleNamespace(
                                     label="", value="", style="SECONDARY")))


def chat(scene, session_id):
    """The scene properties the chat registers."""
    scene.mixie_session_id, scene.mixie_chat_state, scene.mixie_run_id = session_id, "IDLE", ""
    scene.mixie_run_open, scene.mixie_chat_layout_epoch = False, 0
    scene.mixie_chat_messages = Items(message)
    return scene


def says(scene, text="Your game is done."):
    reply = scene.mixie_chat_messages.add()
    reply.sender, reply.text, reply.content, reply.bubble_id = "AGENT", text, text, "reply"
    return reply


@pytest.fixture
def app(game, monkeypatch):  # noqa: F811
    """Two scene tabs; the first has a game. The window shows the first."""
    import bpy

    first, second = chat(game, "chat-1"), chat(fakes.Scene("Other", 8), "chat-2")
    first.name = "Desert"
    drivable(first)
    assert agent_api.configure_game({"title": "Redrock Rush"})["ok"]
    context = bpy.context
    window = types.SimpleNamespace(scene=first, screen="screen", cursor_modal_set=lambda _c: None,
                                   cursor_modal_restore=lambda: None)
    context.window_manager = types.SimpleNamespace(windows=[window])
    state = types.SimpleNamespace(first=first, second=second, window=window, timers=[], played=[], context=context,
                                  answer={"ok": True, "opened": True, "url": "http://127.0.0.1:1/"}, bpy=bpy)

    @contextlib.contextmanager
    def override(**members):
        before = context.scene
        context.scene = members.get("scene") or (members["window"].scene if "window" in members else before)
        try:
            yield
        finally:
            context.scene = before

    context.temp_override = override
    monkeypatch.setattr(bpy.data, "scenes", [first, second])
    monkeypatch.setattr(bpy.app, "timers", types.SimpleNamespace(
        is_registered=lambda fn: fn in state.timers, register=lambda fn, **_kw: state.timers.append(fn)))
    monkeypatch.setattr(bpy.app, "handlers", types.SimpleNamespace(load_pre=[]))
    # An earlier test file may have left this module another ``bpy`` than this one.
    monkeypatch.setattr(play_ready, "bpy", bpy)

    def preview_game():
        state.played.append(context.scene)
        return state.answer

    monkeypatch.setattr(api_preview, "preview_game", preview_game)
    monkeypatch.setattr(animation_manager, "start_slide_redraw_burst", lambda: None)
    for module in (message_helpers, game_notice):
        monkeypatch.setattr(module, "redraw_chat_areas", lambda: None)
    monkeypatch.setattr(play_ready, "_offered", None)
    monkeypatch.setattr(play_ready, "_last_play", (None, 0.0))
    play_ready._pending.clear()
    toasts = (play_ready.TOAST_ID, play_ready.FAILED_ID, publish_toasts.TOAST_ID)
    for each in toasts:
        get_notification_store().dismiss(each)

    def tick():
        timers, state.timers = state.timers[:], []
        for timer in timers:
            timer()

    state.tick = tick
    yield state
    play_ready._pending.clear()
    SessionManager._active_scenes.clear()
    for each in toasts:
        get_notification_store().dismiss(each)


def settle(app, scene, state=IDLE):
    SessionManager.set_state(scene, state)
    app.tick()


def turn(app, scene=None, work=lambda: agent_api.build_game()):
    """One whole chat turn that does ``work`` with its scene open."""
    scene = scene or app.first
    SessionManager.set_state(scene, BUSY)
    says(scene)
    with app.context.temp_override(scene=scene):
        work()
    settle(app, scene)


def notices(scene):
    return [m for m in scene.mixie_chat_messages if game_notice.is_play_notice(m.bubble_id)]


def toast(which=play_ready.TOAST_ID):
    return next((item for item in get_notification_store().get_visible() if item.id == which), None)


def nothing(app):
    return not notices(app.first) and not notices(app.second) and toast() is None


# -- what is shown ---------------------------------------------------------------------


def test_a_finished_game_is_offered_in_the_chat_and_in_a_toast(app):
    turn(app)
    (notice,) = notices(app.first)
    assert app.first.mixie_chat_messages[-1] is notice, "right under the reply"
    assert notice.text == notice.content == "“Redrock Rush” is ready to play."
    assert [(a.label, a.value, a.style) for a in notice.action_items] == [("Play game", "play_game", "PRIMARY")]
    shown = toast()
    assert shown.title == "“Redrock Rush” is ready to play" and shown.is_sticky and shown.dismissible
    assert [(a.label, a.operator, a.style) for a in shown.actions] == [("Play game", "mixar.game_play_ready", "primary")]
    assert notices(app.second) == [] and app.played == [], "offered, not opened"


def test_the_feedback_row_stays_on_the_reply(app):
    turn(app)
    assert not is_agent_reply(notices(app.first)[0])
    EventProcessor._show_feedback_on_last_agent_message(app.first)
    assert [m.bubble_id for m in app.first.mixie_chat_messages if m.feedback_visible] == ["reply"]


def test_the_next_game_replaces_the_button_and_the_toast(app):
    turn(app)
    epoch = app.first.mixie_chat_layout_epoch
    turn(app, work=lambda: (agent_api.configure_game({"title": "Night Rush"}), agent_api.build_game()))
    (notice,) = notices(app.first)
    assert "Night Rush" in notice.text and app.first.mixie_chat_messages[-1] is notice
    assert "Night Rush" in toast().title and app.first.mixie_chat_layout_epoch > epoch
    assert sum(item.id == play_ready.TOAST_ID for item in get_notification_store().get_visible()) == 1


def test_it_leaves_the_publish_toast_alone(app):
    get_notification_store().push("info", "Publish?", id=publish_toasts.TOAST_ID, ttl_ms=0)
    turn(app)
    assert toast() is not None and toast(publish_toasts.TOAST_ID).title == "Publish?"


# -- when it is not --------------------------------------------------------------------


def test_nothing_while_mixie_still_works(app):
    SessionManager.set_state(app.first, BUSY)
    assert agent_api.build_game()["ok"]
    app.tick()
    assert nothing(app)
    settle(app, app.first)
    assert notices(app.first) and toast()


def test_an_open_run_is_still_working_and_is_offered_once_when_it_closes(app):
    SessionManager.set_state(app.first, BUSY)
    SessionManager.set_run(app.first, "run-1", True)
    assert agent_api.build_game()["ok"]
    settle(app, app.first)
    assert nothing(app), "its workers still build"
    SessionManager.set_state(app.first, BUSY)  # the wake-up turn
    SessionManager.set_run(app.first, "", False)
    app.tick()
    assert nothing(app)
    settle(app, app.first)
    assert len(notices(app.first)) == 1


def test_a_run_that_closes_after_its_turn_is_offered_then(app):
    SessionManager.set_state(app.first, BUSY)
    SessionManager.set_run(app.first, "run-1", True)
    agent_api.build_game()
    settle(app, app.first)
    SessionManager.set_run(app.first, "", False)
    app.tick()
    assert len(notices(app.first)) == 1


def test_a_question_waits_for_its_answer(app):
    SessionManager.set_state(app.first, BUSY)
    agent_api.build_game()
    settle(app, app.first, ASKING)
    assert nothing(app)
    SessionManager.set_state(app.first, BUSY)
    settle(app, app.first)
    assert len(notices(app.first)) == 1


def test_a_turn_that_built_nothing_offers_nothing(app):
    turn(app)
    get_notification_store().dismiss(play_ready.TOAST_ID)
    app.first.mixie_chat_messages.clear()
    turn(app, work=lambda: None)
    assert nothing(app) and play_ready._offer_settled not in app.timers


def test_a_build_outside_any_turn_offers_nothing_then_or_later(app):
    assert agent_api.build_game()["ok"]
    turn(app, work=lambda: None)
    assert nothing(app)


def test_a_game_that_no_longer_builds_is_not_offered(app):
    def work():
        assert agent_api.build_game()["ok"]
        assert agent_api.configure_game({"rules": {"mode": "reach_goal"}})["ok"]  # and there is no goal
        assert not agent_api.build_game()["ok"]
    turn(app, work=work)
    assert nothing(app)


def test_a_build_the_scene_has_moved_on_from_is_not_offered(app):
    def work():
        assert agent_api.build_game()["ok"]
        app.first.objects[0].location = (0, 0, -3)
    turn(app, work=work)
    assert build.current(app.first).stale(app.first) and nothing(app)


def test_a_turn_stopped_over_a_question_leaves_nothing_for_the_next(app):
    SessionManager.set_state(app.first, BUSY)
    agent_api.build_game()
    app.first.objects[0].location = (0, 0, -3)  # half way through a change
    settle(app, app.first, ASKING)
    settle(app, app.first)  # Stop
    turn(app, work=lambda: None)
    assert nothing(app) and play_ready._pending == {}


def test_a_new_chat_is_not_told_of_the_old_ones_game(app):
    SessionManager.set_state(app.first, BUSY)
    agent_api.build_game()
    app.first.mixie_session_id = "chat-3"
    settle(app, app.first)
    assert nothing(app) and play_ready._pending == {}


def test_another_file_forgets_all_of_it(app):
    turn(app)
    SessionManager.set_state(app.first, BUSY)
    agent_api.build_game()
    (handler,) = app.bpy.app.handlers.load_pre
    handler("other.blend")
    assert toast() is None and play_ready._pending == {} and play_ready._offered is None


# -- which game it plays ---------------------------------------------------------------


def test_the_toast_plays_the_scene_that_made_it_from_another_tab(app):
    turn(app)
    app.window.scene = app.context.scene = app.second
    assert play_ready.press_toast() is True
    assert app.played == [app.first] and app.context.scene is app.second
    assert toast() is None, "it was pressed"
    assert notices(app.first), "the chat keeps its button"


def test_a_renamed_scene_is_still_the_one(app):
    turn(app)
    app.context.scene, app.first.name = app.second, "Renamed"
    assert play_ready.press_toast() and app.played == [app.first]


def test_the_chat_button_plays_the_scene_whose_chat_it_is_in(app):
    turn(app)
    app.context.scene = app.second
    game_notice.pressed(app.first)
    assert app.played == [], "not inside the click handler"
    app.tick()
    assert app.played == [app.first] and toast() is None


def test_a_double_click_opens_one_tab(app):
    turn(app)
    game_notice.pressed(app.first)
    game_notice.pressed(app.first)
    app.tick()
    assert app.played == [app.first]


def test_a_double_click_on_the_toast_opens_one_tab_and_complains_of_nothing(app):
    turn(app)
    assert play_ready.press_toast() and play_ready.press_toast()  # each click has its own timer
    assert app.played == [app.first] and toast(play_ready.FAILED_ID) is None


def test_the_check_at_a_turns_end_reads_the_scene_through_a_window(app, monkeypatch):
    """A timer has none, and Blender then answers with another view layer than the build's."""
    windows, stale, override = [], build.BuildInfo.stale, app.context.temp_override

    @contextlib.contextmanager
    def watched(**members):
        windows.append(members.get("window"))
        with override(**members):
            yield
        windows.pop()

    monkeypatch.setattr(app.context, "temp_override", watched)
    monkeypatch.setattr(build.BuildInfo, "stale", lambda info, scene: windows != [app.window] or stale(info, scene))
    turn(app)
    assert len(notices(app.first)) == 1


def test_playing_another_scenes_game_keeps_the_toast(app):
    turn(app)
    assert play_ready.play(app.second)["played"] and toast() is not None


def test_a_scene_that_was_closed_is_said_to_be(app):
    turn(app)
    app.bpy.data.scenes.remove(app.first)
    assert play_ready.press_toast() is False and app.played == [] and toast() is None
    assert toast(play_ready.FAILED_ID).body == "The scene of this game is no longer open."


def test_a_render_in_the_way_is_said_and_the_button_stays(app):
    turn(app)
    app.answer = {"ok": False, "error": api_preview.RENDERING, "error_code": "render_in_progress"}
    assert play_ready.press_toast() is False
    assert "rendering or baking" in toast(play_ready.FAILED_ID).body and toast() is not None
    app.answer = {"ok": True, "opened": True, "url": ""}
    assert play_ready.press_toast() is True and toast(play_ready.FAILED_ID) is None


def test_a_game_that_broke_since_is_said_in_plain_words(app):
    turn(app)
    app.answer = {"ok": False, "error": "configure_game({...}) first", "errors": ["x"]}
    assert play_ready.press_toast() is False and toast() is None
    assert "Ask Mixie to finish it" in toast(play_ready.FAILED_ID).body


def test_without_a_browser_the_address_is_said(app):
    turn(app)
    app.answer = {"ok": True, "opened": False, "url": "http://127.0.0.1:5/"}
    assert play_ready.press_toast() is True
    assert toast(play_ready.FAILED_ID).title == "The game is running at http://127.0.0.1:5/"


# -- the chat around it ------------------------------------------------------------------


def chat_operators(name, monkeypatch):
    """The real operators of a chat file; ``bpy.types.Operator`` is a mock in this suite."""
    fake = MagicMock()
    fake.types.Operator = object
    full = f"mixar.modules.space_mixie_chat.ui.operators.{name}_under_test"
    spec = importlib.util.spec_from_file_location(full, CHAT_OPS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as while_it_loads:
        while_it_loads.setitem(sys.modules, "bpy", fake)
        while_it_loads.setitem(sys.modules, "bpy.types", fake.types)
        while_it_loads.setitem(sys.modules, "bpy.props", fake.props)
        spec.loader.exec_module(module)
    return module


def test_the_click_reaches_the_game_and_never_the_backend(app, monkeypatch):
    turn(app)
    (notice,) = notices(app.first)
    operator = chat_operators("chat_special_ops", monkeypatch).MIXIE_CHAT_OT_select_slot_action()
    operator.bubble_id, operator.action_value = notice.bubble_id, notice.action_items[0].value
    monkeypatch.setattr(SessionManager, "is_connected", lambda *_a: pytest.fail("it was about to be sent"))
    assert operator.execute(types.SimpleNamespace(scene=app.first)) == {"FINISHED"}
    app.tick()
    assert app.played == [app.first] and notice.action_items, "it can be pressed again"


def test_stop_and_escape_take_a_question_away_but_not_the_button(app, monkeypatch):
    turn(app)
    question = says(app.first, "Which colour?")
    question.action_items.add()
    question.input_type = "choice"
    chat_operators("session_ops", monkeypatch).MIXIE_CHAT_OT_abort_session._clear_interrupt_prompt(
        types.SimpleNamespace(scene=app.first))
    assert not question.action_items and question.input_type == ""
    assert len(notices(app.first)[0].action_items) == 1


def test_an_archived_chat_makes_no_promise_without_a_button(app):
    turn(app)
    kept = chat_history._sanitize_snapshot([
        {"bubble_id": m.bubble_id, "content": m.content} for m in app.first.mixie_chat_messages]
        + [{"bubble_id": LOCAL_NOTICE_PREFIX + "1", "content": "I created “B”."}])
    assert [m["content"] for m in kept] == ["Your game is done.", "I created “B”."]


# -- an AI app's work, which has no chat turn ------------------------------------------------


def test_an_apps_preview_shows_the_toast_alone(app, monkeypatch):
    monkeypatch.setattr("mixar.config.agent_guard.called_from_agent_script", lambda: True)
    SessionManager.set_state(app.first, BUSY)  # as the lease does
    monkeypatch.setitem(lease._operations, "chat-1", object())
    assert agent_api.build_game()["ok"]
    play_ready.previewed("Redrock Rush")
    assert "Redrock Rush" in toast().title
    monkeypatch.delitem(lease._operations, "chat-1")
    settle(app, app.first)
    turn(app, work=lambda: None)
    assert notices(app.first) == []


def test_a_preview_by_the_user_or_by_mixie_shows_none_yet(app, monkeypatch):
    monkeypatch.setitem(lease._operations, "chat-1", object())
    play_ready.previewed("Redrock Rush")  # the user's click beside an app's work
    monkeypatch.delitem(lease._operations, "chat-1")
    monkeypatch.setattr("mixar.config.agent_guard.called_from_agent_script", lambda: True)
    play_ready.previewed("Redrock Rush")  # Mixie's own: the turn's end offers it
    assert toast() is None
