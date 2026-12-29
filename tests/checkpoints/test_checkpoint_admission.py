# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reviewer's t_admit.py cases with a controlled clock and the real checkpoint store."""
import ast
from pathlib import Path
import sys
from unittest.mock import MagicMock
from types import SimpleNamespace as NS

import pytest

from test_async_snapshots import running, _live_tab


class Rows(list):
    def add(self):
        self.append(NS(attachments=Rows(), bubble_id=""))
        return self[-1]

    def remove(self, index):
        del self[index]


@pytest.fixture
def ready(tc, running, monkeypatch):
    from mixar.modules.space_mixie_chat.core import checkpoint_admission as admission
    from mixar.modules.space_mixie_chat import constants

    r = running
    _live_tab(tc, r)
    r.scene.mixie_chat_messages = Rows(r.scene.mixie_chat_messages)
    r.scene.mixie_chat_pending_attachments = Rows([NS(image_path="original", image_source="FILE")])
    r.scene.mixie_chat_auto_mode = True
    monkeypatch.setattr(constants, "SessionState", NS(IDLE=tc.session.state))
    r.sent, r.holds, r.notes, r.attempts = [], [], [], []
    r.admission = admission
    monkeypatch.setattr(admission, "_notice", lambda *args: r.notes.append(args))
    r.wm.busy = True
    r.wm.mixar_snapshot_waiting = r.holds.append
    r.wm.mixar_snapshot_ready = lambda: not r.wm.busy
    capture = tc.m.capture

    def record(scene, text, **kw):
        assert scene is r.scene
        assert all(not m.bubble_id.startswith("held_") for m in scene.mixie_chat_messages)
        r.attempts.append(text)
        return capture(scene, text, **kw)

    def dispatch(scene, payload):
        assert scene is r.scene and scene.mixie_chat_mode == "AGENT"
        assert scene.mixie_chat_auto_mode
        assert payload.user_message.attachments[0].image_path == "original"
        assert payload.image_attachments == [{"base64": "encoded"}]
        assert payload.mark_context == {"points": [2]}
        r.sent.append(payload.text)
        payload.user_message.bubble_id = "cmd"
        return True, ""

    monkeypatch.setattr(tc.m, "capture", record)
    core = admission.__package__ + "."
    monkeypatch.setitem(sys.modules, core+"composer_send", NS(send_user_message=dispatch))
    monkeypatch.setitem(sys.modules, core+"turn_transport", NS(get_turn_handler=lambda _: None))
    monkeypatch.setattr(sys.modules[core+"message_helpers"], "add_turn_placeholder",
                        lambda s: s.mixie_chat_messages.add(), raising=False)
    r.dispatch = dispatch
    yield r
    admission.cancel()


@pytest.fixture
def held(ready):
    r = ready
    admission = r.admission
    assert admission.admit(r.scene, "draft", NS(message_override="", preserve_composer=False)) == (None, True)
    msg = r.scene.mixie_chat_messages[-1]
    assert msg.text == "draft" and not r.wm.captured
    msg.attachments.add().image_path = "original"
    payload = NS(text="draft", image_attachments=[{"base64": "encoded"}],
                 mark_context={"points": [2]})
    admission.freeze(payload, msg)
    payload.mark_context["points"].clear()
    payload.image_attachments.clear()
    r.scene.mixie_chat_input = ""
    r.scene.mixie_chat_pending_attachments.clear()
    return r


@pytest.mark.parametrize("change", ["idle", "draft", "attachment", "mode", "tab", "video", "other_bubble"])
def test_held_send_is_detached(tc, held, change):
    r = held
    assert r.admission._retry() > 0 and not r.sent
    if change == "tab":
        other = NS(session_uid=51)
        tc.bpy.data.scenes.insert(0, other)
        r.wm.windows[0].scene = other
    if change == "draft":
        r.scene.mixie_chat_input = "hello, and"
    if change == "mode":
        r.scene.mixie_chat_mode = "GENERATE"
        r.scene.mixie_chat_auto_mode = False
    if change == "other_bubble":
        r.scene.mixie_chat_messages.add().bubble_id = "notice"
    if change in ("attachment", "video"):
        path = "movie.mp4" if change == "video" else "new.jpg"
        r.scene.mixie_chat_pending_attachments.append(NS(image_path=path, image_source="FILE"))
    r.wm.busy = False
    assert r.admission._retry() is None
    assert r.sent == ["draft"] and not r.notes and not r.admission.waiting()
    assert r.holds[0] and not r.holds[-1]
    assert r.scene.mixie_chat_input == ("hello, and" if change == "draft" else "")
    if change == "mode":
        assert r.scene.mixie_chat_mode == "GENERATE" and not r.scene.mixie_chat_auto_mode
    if change in ("attachment", "video"):
        assert r.scene.mixie_chat_pending_attachments[0].image_path == path
    assert len(r.wm.captured) == 1
    assert r.q._queue[0].record["request_id"] == "cmd"
    tc.bpy.context.temp_override.assert_called_once_with(scene=r.scene)


def test_deadline_attempts_even_when_hint_false(held):
    r = held
    r.wm.mixar_snapshot_ready = lambda: False
    r.wm.busy = False
    r.admission._waiting["until"] = 0
    assert r.admission._retry() is None
    assert r.attempts == ["draft", "draft"] and r.sent == ["draft"]


def assert_warned_once(r):
    assert r.admission._retry() is None  # stale tick cannot send again
    assert r.sent == ["draft"] and not r.admission.waiting()
    assert len(r.notes) == 1 and "No checkpoint" in r.notes[0][1]
    assert not r.holds or not r.holds[-1]
    assert not any(m.bubble_id.startswith("held_") for m in r.scene.mixie_chat_messages)


def test_writer_outlasts_grace(tc, held):
    r = held
    r.scene.mixie_chat_input = "next"
    r.scene.mixie_chat_mode = "GENERATE"
    r.wm.windows[0].scene = NS(session_uid=51)
    for _ in range(5):
        assert r.admission._retry() > 0 and not r.sent
    r.admission._waiting["until"] = 0
    assert r.admission._retry() is None
    assert r.attempts == ["draft", "draft"]
    assert_warned_once(r)
    assert r.scene.mixie_chat_input == "next" and r.scene.mixie_chat_mode == "GENERATE"
    tc.bpy.context.temp_override.assert_called_once_with(scene=r.scene)


@pytest.mark.parametrize("reason", ["load", "close", "session"])
def test_cancel_visible_and_never_retargets(tc, held, reason):
    r = held
    if reason == "load":
        r.admission.cancel()
        assert r.scene.mixie_chat_input == "draft"
        assert r.scene.mixie_chat_pending_attachments[0].image_path == "original"
    else:
        if reason == "close":
            tc.bpy.data.scenes.clear()
        else:
            r.scene.mixie_session_id = "different"
        r.admission._retry()
    assert not r.sent and not r.admission.waiting() and r.notes
    assert not r.holds[-1]


def test_delivery_failure_preserves_new_draft(tc, held, monkeypatch):
    r = held
    core = r.admission.__package__ + "."
    notices = sys.modules[core+"message_helpers"].add_agent_message
    monkeypatch.setattr(sys.modules[core+"composer_send"], "send_user_message",
                        lambda s, payload: (False, "offline"))
    monkeypatch.setitem(sys.modules, core+"queue_processor", NS(get_event_processor=lambda: NS(
        _clear_loader_bubbles=lambda s: s.mixie_chat_messages.pop())))
    r.scene.mixie_chat_input = "x" * 65536
    r.wm.busy = False
    assert r.admission._retry() is None
    assert not r.admission.waiting() and r.notes
    assert r.scene.mixie_chat_input == "x" * 65536
    assert notices.call_args.args[1].endswith("draft")
    assert len(r.scene.mixie_chat_messages) == 1


def fail(*args, **kwargs):
    raise OSError("unavailable")


@pytest.mark.parametrize("failure", ["capture", "exception", "hint", "bubble", "override"])
def test_held_failure_sends_original_once(tc, held, monkeypatch, failure):
    r = held
    r.wm.windows[0].scene = NS(session_uid=51)
    r.scene.mixie_chat_input = "later"
    r.scene.mixie_chat_mode = "GENERATE"
    r.wm.busy = False
    if failure == "hint":
        r.wm.mixar_snapshot_ready = fail
    elif failure == "bubble":
        monkeypatch.setattr(r.admission, "_remove", fail)
    elif failure == "override":
        tc.bpy.context.temp_override.side_effect = fail
    else:
        monkeypatch.setattr(tc.m, "capture", fail if failure == "exception" else lambda *a, **kw: None)
    assert r.admission._retry() is None
    assert_warned_once(r)
    assert r.scene.mixie_chat_input == "later" and r.scene.mixie_chat_mode == "GENERATE"


def _execute(tc, r, monkeypatch):
    """Exercise the real Send operator body even though bpy.types.Operator is a mock."""
    root = Path(__file__).parents[2] / "src/scripts/mixar/modules/space_mixie_chat"
    source = root / "ui/operators/chat_ops.py"
    tree = ast.parse(source.read_text())
    execute = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "execute")
    core = r.admission.__package__
    package = core.rsplit(".", 1)[0]
    stub = MagicMock()
    stub.defer_send.return_value = stub.defer_until_idle.return_value = False
    for name in ("voice", "scribble", "asset_choice_previews"):
        monkeypatch.setattr(sys.modules[core], name, stub, raising=False)
    bridge = NS(flush_for_send=lambda _: None, finish_send=lambda _: None,
                prepare_for_send=lambda _: ({"points": [2]}, []),
                preview=NS(outgoing_attachments=lambda s: list(s.mixie_chat_pending_attachments)))
    monkeypatch.setitem(sys.modules, "mixar.modules.scribble_mark.core", NS(
        chat_bridge=bridge, feedback=NS(current=lambda _: None)))
    ops = NS(message_override="", preserve_composer=False, report=MagicMock())
    r.scene.mixie_chat_pending_attachments[0].scribble_view = ""
    r.scene.mixie_chat_pending_attachments[0].display_name = "reference"
    env = dict(__package__=package+".ui.operators", checkpoint_admission=r.admission,
               model_change_pending=lambda _: False, get_metrics=MagicMock(),
               get_session_manager=lambda: tc.session, SessionState=NS(MODIFYING=1, AWAITING_INPUT=2),
               is_interjection=lambda _: False, joins_running_task=lambda _: False,
               held_sends=NS(is_flushing=lambda: False, should_hold=lambda _: False),
               MAX_MESSAGE_LENGTH=100000, DEV_MODE=False, logger=r.admission.logger,
               get_connection_manager=lambda: NS(is_connected=True),
               get_jsonrpc_client=lambda: NS(connection_id="qa"),
               capture_agent_message=MagicMock(), redraw_chat_areas=MagicMock(),
               get_image_encoder=MagicMock(), encode_outgoing_attachments=lambda *a: ["encoded"],
               resolve_attachment_names=lambda a: (["image"], []),
               pair_names_with_images=lambda data, names: [{"base64": data[0]}],
               legacy_attachment_names=lambda _: ["image"], OutgoingMessage=NS,
               send_user_message=r.dispatch, rpt_=lambda s: s)
    env["get_metrics"].return_value.stop_timer.return_value = None
    exec(compile(ast.Module([execute], []), str(source), "exec"), env)
    return env["execute"](ops, NS(scene=r.scene, window_manager=r.wm))


@pytest.mark.parametrize("failure", ["disk", "encoder", "timer", "handler", "bubble", "freeze"])
def test_immediate_failure_never_vetoes_operator(tc, ready, monkeypatch, failure):
    r = ready
    if failure == "disk":
        monkeypatch.setattr(tc.m, "session_dir", fail)
    elif failure == "encoder":
        r.wm.mixar_snapshot_start = lambda *a, **kw: -1
    elif failure == "timer":
        register = tc.bpy.app.timers.register
        register.side_effect = lambda fn, **kw: fail() if fn is r.admission._retry else None
    elif failure == "handler":
        tc.bpy.app.handlers.exit_pre = [r.q._exit]
        tc.bpy.app.handlers.load_pre = NS(append=fail)
    elif failure == "freeze":
        monkeypatch.setattr(r.admission, "deepcopy", fail)
    else:
        monkeypatch.setattr(r.admission, "_bubble", fail)
    assert _execute(tc, r, monkeypatch) == {"FINISHED"}
    assert_warned_once(r)
    assert len(r.scene.mixie_chat_messages) == 3  # previous, user, placeholder
    assert r.scene.mixie_chat_input == ""
    assert r.admission.cancel not in tc.bpy.app.handlers.exit_pre


def test_second_send_ends_first_grace_in_order(tc, held, monkeypatch):
    r = held
    r.scene.mixie_chat_input = "next"
    r.scene.mixie_chat_pending_attachments.append(NS(image_path="original", image_source="FILE"))
    # Explicitly leave the transport idle between clicks to exercise two fresh turns.
    assert _execute(tc, r, monkeypatch) == {"FINISHED"}
    assert r.sent == ["draft"] and r.admission.waiting()
    assert r.attempts == ["draft", "draft", "next"]
    r.wm.busy = False
    assert r.admission._retry() is None
    assert r.sent == ["draft", "next"] and len(r.notes) == 1
    assert r.attempts == ["draft", "draft", "next", "next"]
    assert r.admission._retry() is None and len(r.sent) == 2


def test_transport_refuses_after_capture_failure(tc, ready, monkeypatch):
    r = ready
    monkeypatch.setattr(tc.m, "session_dir", fail)
    r.dispatch = MagicMock(return_value=(False, "offline"))
    assert _execute(tc, r, monkeypatch) == {"CANCELLED"}
    r.dispatch.assert_called_once()
    assert r.scene.mixie_chat_input == "draft"
    assert r.scene.mixie_chat_pending_attachments[0].image_path == "original"
    assert not r.admission.waiting() and not r.notes


def test_failed_animation_timer_after_placeholder_insertion(tc, ready, monkeypatch):
    r = ready

    def broken_loader(scene):
        scene.mixie_chat_messages.add()
        fail()

    monkeypatch.setattr(sys.modules[r.admission.__package__+".message_helpers"],
                        "add_turn_placeholder", broken_loader)
    tc.bpy.app.timers.register.side_effect = fail
    assert _execute(tc, r, monkeypatch) == {"FINISHED"}
    assert_warned_once(r)


def test_failed_bubble_recreation_with_empty_history(tc, held, monkeypatch):
    r = held
    r.scene.mixie_chat_messages.remove(0)
    r.admission._waiting["until"] = 0
    monkeypatch.setattr(r.admission, "_bubble", fail)

    def dispatch(scene, payload):
        assert scene is r.scene and payload.user_message is None
        assert payload.image_attachments == [{"base64": "encoded"}]
        r.sent.append(payload.text)
        return True, ""

    monkeypatch.setattr(sys.modules[r.admission.__package__+".composer_send"], "send_user_message", dispatch)
    assert r.admission._retry() is None
    assert_warned_once(r)
