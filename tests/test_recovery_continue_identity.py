# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mixar.modules.session_recovery import runtime
from mixar.modules.space_mixie_chat.core import parked_resume


class Messages(list):
    def remove(self, index):
        self.pop(index)


@pytest.fixture
def recovery(monkeypatch):
    timers = []
    calls = Mock()

    def send(scene, *, text):
        calls(scene, text)
        scene.mixie_chat_messages.append(SimpleNamespace(bubble_id="new-turn", sender="USER"))
        return True

    monkeypatch.setattr(runtime.bpy.app.timers, "register", lambda fn, **kwargs: timers.append(fn))
    monkeypatch.setattr(runtime, "_notice_saved_at", {"crash-resume-test": 1234})
    monkeypatch.setattr(runtime, "_continue_sent", {})
    monkeypatch.setattr(runtime, "_pending_continue", set())
    monkeypatch.setattr(runtime, "_redraw", Mock())
    monkeypatch.setattr(runtime.telemetry, "track", Mock())
    monkeypatch.setattr(parked_resume, "send_continue", send)
    notice = SimpleNamespace(
        sender="AGENT", bubble_id="crash-resume-test",
        action_items=[SimpleNamespace(value="crash_continue:s1")],
    )
    scene = SimpleNamespace(session_uid=42, mixie_session_id="s1", mixie_chat_messages=Messages([notice]))
    scenes = [scene]
    monkeypatch.setattr(runtime.bpy.data, "scenes", scenes)
    return SimpleNamespace(scene=scene, scenes=scenes, timers=timers, calls=calls)


def test_repeated_clicks_send_once_and_track_the_new_turn(recovery):
    for _ in range(2):
        assert runtime.continue_deferred(recovery.scene, "s1", "crash-resume-test")
    assert len(recovery.timers) == 1
    recovery.timers[0]()

    recovery.calls.assert_called_once_with(recovery.scene, runtime.CONTINUE_TEXT)
    assert runtime._continue_sent["new-turn"][:2] == ("s1", 1234)
    assert [m.bubble_id for m in recovery.scene.mixie_chat_messages] == ["new-turn"]


@pytest.mark.parametrize("changed", ["scene", "chat", "dismissed"])
def test_continue_drops_stale_actions(recovery, changed):
    assert runtime.continue_deferred(recovery.scene, "s1", "crash-resume-test")
    if changed == "scene":
        recovery.scenes[0] = SimpleNamespace(**vars(recovery.scene))
        recovery.scenes[0].session_uid = 43
    elif changed == "chat":
        recovery.scene.mixie_session_id = "s2"
    else:
        runtime.remove_notice(recovery.scene)
    recovery.timers[0]()

    recovery.calls.assert_not_called()
    assert not runtime._pending_continue


def test_a_refusal_cannot_restore_a_notice_into_a_different_chat(recovery, monkeypatch):
    runtime._continue_sent["new-turn"] = ("s1", 1234, 0.0)
    recovery.scene.mixie_session_id = "s2"
    add_notice = Mock()
    monkeypatch.setattr(runtime, "add_continue_notice", add_notice)

    runtime.continue_refused(recovery.scene, "new-turn")

    add_notice.assert_not_called()
    assert not runtime._continue_sent
