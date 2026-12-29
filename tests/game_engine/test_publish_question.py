# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What the user is asked is what goes online: the whole title, and the version
the dialog spoke of. The real operator, on ``test_approvals.py``'s stand-ins."""

import types

import pytest
from test_approvals import approve, bpy, ops, store, waiting  # noqa: F401 - fixtures

from mixar.modules.common.notifications.store import get_notification_store
from mixar.modules.common.notifications.toast_layout import layout_toast
from mixar.modules.game_engine.core import publish_job, publish_state, publish_toasts

LONG = ("Neon Canyon Rally: The Endless Night Drive Through The Desert Of A Thousand Suns" + "!" * 80)[
    :publish_state.TITLE_LIMIT]


def shown():
    return next(item for item in get_notification_store().get_visible() if item.id == publish_toasts.TOAST_ID)


def test_the_whole_title_is_in_the_toast_and_the_dialog(ops, store):  # noqa: F811
    publish = store.request(LONG, 1, 0, game="as asked")
    for show in (publish_toasts.ask, publish_toasts.uploading,
                 lambda one: publish_toasts.outcome(types.SimpleNamespace(
                     status="ready", title=one.title, url="https://play.mixar.test/x"))):
        show(publish)
        assert LONG in shown().title
    ops.press().invoke(ops.context, None)
    assert LONG in ops.dialogs[0]["title"]


def test_the_toast_draws_every_word_of_it(ops, store):  # noqa: F811
    publish_toasts.ask(store.request(LONG, 1, 0))
    card = layout_toast(shown(), width=340, scale=1.0, font_size=13, measure=lambda text: len(text) * 7.0)
    title = next(block for block in card["blocks"] if block["kind"] == "title")
    assert len(title["lines"]) > 1 and LONG in " ".join(title["lines"])


def test_the_dialog_of_an_unchanged_game_says_nothing_of_versions(ops, waiting):  # noqa: F811
    ops.press().invoke(ops.context, None)
    assert "changed" not in ops.dialogs[0]["message"]


def test_the_dialog_says_when_the_game_changed_since_the_question(ops, waiting):  # noqa: F811
    ops.game = "edited"
    operator = ops.press()
    operator.invoke(ops.context, None)
    message = ops.dialogs[0]["message"]
    assert "Anyone with the link" in message and "The version you have now will be published" in message
    assert operator.execute(ops.context) == {"FINISHED"} and ops.began == [waiting.publish_id]


def test_a_change_behind_the_open_dialog_publishes_nothing(ops, store, waiting):  # noqa: F811
    operator = ops.press()
    operator.invoke(ops.context, None)
    ops.game = "edited while the dialog was open"
    assert operator.execute(ops.context) == {"CANCELLED"}
    assert ops.began == [] and store.waiting() == waiting, "the question stays"
    assert "nothing was published" in operator.reports[0][1]
    again = ops.press()
    again.invoke(ops.context, None)
    assert "The version you have now" in ops.dialogs[1]["message"]
    assert again.execute(ops.context) == {"FINISHED"} and ops.began == [waiting.publish_id]


def test_a_scene_that_is_gone_is_not_called_changed(ops, waiting):  # noqa: F811
    ops.game = ""
    ops.press().invoke(ops.context, None)
    assert "changed" not in ops.dialogs[0]["message"]


@pytest.fixture
def real_game(monkeypatch, store):  # noqa: F811
    """``publish_job``'s own reading of the game, over a scene this test edits."""
    from mixar.modules.game_engine.core import build

    scene = types.SimpleNamespace(session_uid=11, name="Scene", content="v1")
    monkeypatch.setattr(build, "_mark", lambda one: one.content)
    monkeypatch.setattr(publish_job, "find_scene", lambda key, _generation: scene if key == 11 else None)
    monkeypatch.setattr(publish_job, "ensure_handlers", lambda: None)
    monkeypatch.setattr(publish_job.bpy.app.timers, "register", lambda *_args, **_kwargs: None)
    return scene


def test_the_question_remembers_the_game_it_was_asked_about(real_game):
    publish = publish_job.ask("Canyon Run", real_game, "")
    assert publish.game == "v1" == publish_job.game_now(publish)
    real_game.content = "v2"
    assert publish_job.game_now(publish) == "v2" != publish.game
    gone = publish_state.Publish("pub_x", "Canyon Run", 99, 0)
    assert publish_job.game_now(gone) == ""
