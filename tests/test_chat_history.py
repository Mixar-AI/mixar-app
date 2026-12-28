# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A failed History write must be visible without blocking the next chat."""

import errno
import importlib.util
import sys
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mixar.modules.space_mixie_chat.tests._open_run_support import (
    _scene, clean_state, live_bpy,  # noqa: F401
)
from mixar.modules.common.notifications import NotificationStore, toast_timer
from mixar.modules.space_mixie_chat.core import chat_history, executor, queue_processor, ui_utils

WARNING = "Could not save the chat to History"


@pytest.fixture
def store(monkeypatch, live_bpy):
    monkeypatch.setattr(ui_utils, "bpy", live_bpy)
    window = Mock()
    window.screen.areas = [SimpleNamespace(type="VIEW_3D")]
    monkeypatch.setattr(ui_utils.bpy.context.window_manager, "windows", [window])
    monkeypatch.setattr(NotificationStore, "_instance", None)
    monkeypatch.setattr(toast_timer, "ensure_toast_timer_running", Mock())
    return NotificationStore()


def _assert_warning(store):
    assert [(item.type.value, item.title) for item in store.get_visible()] == [("warning", WARNING)]


@pytest.fixture
def scene(monkeypatch, live_bpy, tmp_path):
    scene = _scene()
    scene.session_uid = 1
    message = scene.mixie_chat_messages.add()
    message.sender, message.text = "USER", "Build a lamp"
    message.bl_rna = SimpleNamespace(properties={"sender": None, "text": None})
    live_bpy.data.scenes.append(scene)
    monkeypatch.setattr(live_bpy.data, "filepath", "")
    monkeypatch.setattr(chat_history, "_mixar_home", lambda: str(tmp_path))
    monkeypatch.setattr(chat_history, "_cached_sessions", None)
    monkeypatch.setattr(chat_history, "DEV_MODE", False)
    for name in ("markdown_parser", "lane_scene_sweep"):
        monkeypatch.setitem(sys.modules, "mixar.modules.space_mixie_chat.core." + name, Mock())
    return scene


@pytest.fixture
def full_disk(monkeypatch):
    write = Mock(side_effect=OSError(errno.ENOSPC, "Disk full"))
    monkeypatch.setattr(chat_history, "_atomic_write_json", write)
    return write


def _operators(monkeypatch, name):
    # Load real operator methods against a plain base instead of bpy's MagicMock.
    monkeypatch.setattr(sys.modules["bpy.types"], "Operator", object)
    spec = importlib.util.find_spec("mixar.modules.space_mixie_chat.ui.operators." + name)
    ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ops)
    ops.send_cancel_request_async = Mock()
    return ops


@pytest.mark.parametrize("editor", ["VIEW_3D", "IMAGE_EDITOR"])
def test_new_chat_warns_and_still_starts(scene, full_disk, store, monkeypatch, editor):
    wm = ui_utils.bpy.context.window_manager
    wm.windows[0].screen.areas[0].type = editor
    menu = Mock()
    monkeypatch.setattr(wm, "popup_menu", lambda draw: draw(menu, ui_utils.bpy.context))
    new_chat = _operators(monkeypatch, "session_ops").MIXIE_CHAT_OT_new_session()
    new_chat.report = Mock()
    assert new_chat.execute(SimpleNamespace(scene=scene)) == {"FINISHED"}
    assert not scene.mixie_chat_messages and not scene.mixie_session_id
    assert not chat_history.list_sessions()
    new_chat.report.assert_not_called()
    if editor == "VIEW_3D":
        _assert_warning(store)
        menu.layout.label.assert_not_called()
    else:
        menu.layout.label.assert_called_once()
        assert menu.layout.label.call_args.kwargs["text"] == WARNING
        assert not store.get_visible()  # No second warning when the viewport returns.


@pytest.mark.parametrize("same_session", [True, False])
def test_saving_another_tab_cannot_dismiss_the_warning(scene, store, monkeypatch, same_session):
    older = deepcopy(scene)
    older.name, older.session_uid = "Other", 2
    if not same_session:
        older.mixie_session_id = "sid-2"
    second = scene.mixie_chat_messages.add()
    second.sender, second.text = "USER", "Add a shade"
    second.bl_rna = scene.mixie_chat_messages[0].bl_rna
    start_new_chat = _operators(monkeypatch, "session_ops").start_new_chat
    with monkeypatch.context() as disk:
        disk.setattr(chat_history, "_atomic_write_json", Mock(side_effect=PermissionError))
        start_new_chat(scene)
    start_new_chat(older)
    assert chat_history.list_sessions()[0]["message_count"] == 1
    _assert_warning(store)


@pytest.mark.parametrize("existing_index", [False, True])
def test_failed_index_write_warns_until_dismissed(scene, store, monkeypatch, existing_index):
    if existing_index:
        assert chat_history.list_sessions() == []
    session_id = scene.mixie_session_id
    write = chat_history._atomic_write_json

    def refuse_index(path, data):
        if path.endswith("index.json"):
            raise PermissionError
        write(path, data)

    monkeypatch.setattr(executor, "get_executor", Mock())
    with monkeypatch.context() as disk:
        disk.setattr(chat_history, "_atomic_write_json", refuse_index)
        queue_processor.EventProcessor._handle_agent_complete_internal(Mock(), scene)
    assert chat_history.load_session(session_id)["messages"][0]["text"] == "Build a lamp"
    # Only a missing index triggers a rebuild.
    assert [s["session_id"] for s in chat_history.list_sessions()] == ([] if existing_index else [session_id])
    _assert_warning(store)
    assert chat_history.archive_current(scene)
    _assert_warning(store)
    store.dismiss(store.get_visible()[0].id)
    assert not store.get_visible()


def test_sign_out_shows_one_popup_for_two_failed_chats(scene, full_disk, store, live_bpy, monkeypatch):
    from mixar.modules.space_mixie_chat import core
    from mixar.modules.space_mixie_chat.ui.operators import session_ops

    ops = _operators(monkeypatch, "auth_ops")
    monkeypatch.setattr(session_ops, "send_cancel_request_async", Mock())
    monkeypatch.setattr(core, "get_connection_manager", Mock())
    monkeypatch.setitem(sys.modules, "mixar.bootstrap.analytics_module", Mock())
    for name in ("clear_credentials", "guest", "invalidate_generation_caches", "invalidate_agent_settings",
                 "_clear_account_name", "_clear_byok_state_on_logout", "_clear_referral_state", "threading"):
        monkeypatch.setattr(ops, name, Mock())
    wm = live_bpy.context.window_manager
    wm.windows[0].screen.areas[0].type = "IMAGE_EDITOR"
    monkeypatch.setattr(wm, "popup_menu", Mock())
    logout = ops.MIXIE_CHAT_OT_logout()
    logout.report = Mock()
    for count in (1, 2):
        first, second = deepcopy(scene), deepcopy(scene)
        second.name, second.session_uid, second.mixie_session_id = "Other", 2, "sid-2"
        live_bpy.data.scenes[:] = [first, second]
        assert logout.execute(SimpleNamespace(scene=first, window_manager=wm)) == {"FINISHED"}
        assert not first.mixie_chat_messages and not second.mixie_chat_messages
        assert wm.popup_menu.call_count == count


def test_failed_update_preserves_previous_transcript(scene, monkeypatch):
    assert chat_history.archive_current(scene)
    scene.mixie_chat_messages[0].text = "Add a shade"
    monkeypatch.setattr(chat_history, "_atomic_write_json", Mock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        chat_history.archive_current(scene)
    assert chat_history.load_session(scene.mixie_session_id)["messages"][0]["text"] == "Build a lamp"


def test_history_switch_warns_and_opens_selected_chat(scene, full_disk, store, monkeypatch):
    ops = _operators(monkeypatch, "history_ops")
    record = {"session_id": "other", "title": "Desk", "messages": [{"text": "Build a desk"}]}
    monkeypatch.setattr(chat_history, "load_session", lambda sid: record)
    monkeypatch.setitem(sys.modules, "mixar.modules.space_mixie_chat.core.turn_resume", Mock())
    row = ops.MIXIE_CHAT_OT_open_history_session()
    row.session_id, row.report = "other", Mock()
    assert row.execute(SimpleNamespace(scene=scene, window_manager=Mock())) == {"FINISHED"}
    assert scene.mixie_session_id == "other"
    assert scene.mixie_chat_messages[0].text == "Build a desk"
    _assert_warning(store)


def test_close_tab_warns_and_still_closes(scene, full_disk, store, live_bpy, monkeypatch):
    ops = _operators(monkeypatch, "scene_tab_ops")
    live_bpy.data.scenes.append(_scene("Other", "other"))
    monkeypatch.setattr(ops, "switch_all_windows", Mock())
    monkeypatch.setattr(ops, "slog", Mock())
    monkeypatch.setitem(sys.modules, "mixar.modules.space_mixie_chat.ui.properties.scene_tabs_props", Mock())
    close = ops.MIXIE_CHAT_OT_close_scene_tab()
    close.scene_name, close.report = "", Mock()
    assert close.execute(SimpleNamespace(scene=scene)) == {"FINISHED"}
    assert scene not in live_bpy.data.scenes
    _assert_warning(store)


def test_failed_turn_end_saves_share_one_warning(scene, full_disk, store, monkeypatch):
    monkeypatch.setattr(executor, "get_executor", Mock())
    processor = Mock()
    complete = queue_processor.EventProcessor._handle_agent_complete_internal
    complete(processor, scene)
    assert scene.mixie_chat_messages[0].text == "Build a lamp"
    processor._settle_run_on_complete.assert_called_once_with(scene)
    complete(processor, scene)
    _assert_warning(store)
