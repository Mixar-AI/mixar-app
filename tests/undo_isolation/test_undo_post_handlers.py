# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post callbacks must distinguish a late refusal from a committed tab preload."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mixar.bootstrap import analytics_module
from mixar.modules.common.agent_execution import bindings, document
from mixar.modules.operation_history.core import capture_service as history
from mixar.modules.operation_history.ui.operators.restore import before_edit
from mixar.modules.space_mixie_chat.core import undo_guard as chat


@pytest.fixture
def tabs(monkeypatch):
    shown = SimpleNamespace(name="A", session_uid=11)
    other = SimpleNamespace(name="B", session_uid=22)
    wm = SimpleNamespace(mixar_per_tab_undo=True, mixar_last_undo_document=True,
                         mixar_last_undo_restored=True)
    runtime = SimpleNamespace(context=SimpleNamespace(window_manager=wm))
    for mod in (chat, history, analytics_module):
        monkeypatch.setattr(mod, "bpy", runtime)
    monkeypatch.setattr(document, "_bpy", lambda: runtime)
    monkeypatch.setattr(document, "_document_epoch", 0)
    monkeypatch.setattr(document, "_scene_epochs", {})
    document._on_undo_post(shown)
    assert document.document_epoch() == 1
    wm.mixar_last_undo_document = wm.mixar_last_undo_restored = False
    return shown, other, wm


@pytest.mark.parametrize("post", [document._on_undo_post, document._on_redo_post])
def test_refusal_keeps_both_commit_fences(tabs, post):
    shown, other, wm = tabs
    runs = [bindings.RunBinding(scene.name, scene.name, 1, document_epoch=document.document_epoch(scene))
            for scene in (shown, other)]

    def check_commits():
        return [bindings.check_document_current(run, {"document_epoch": document.document_epoch(scene)})
                for scene, run in zip((shown, other), runs)]

    post(shown)
    assert check_commits() == [None, None]
    assert document.document_epoch(shown) == document.document_epoch(other) == 1
    assert document.document_epoch() == 1
    wm.mixar_last_undo_restored = True
    post(shown)
    stale, current = check_commits()
    assert stale[0] == "stale_epoch" and current is None
    assert document.document_epoch(shown) == 2
    assert document.document_epoch(other) == document.document_epoch() == 1


@pytest.mark.parametrize("pre,post", [(chat._on_undo_pre, chat._on_undo_post),
                                      (chat._on_redo_pre, chat._on_redo_post)])
def test_refusal_discards_snapshots_without_run_repair_or_notice(monkeypatch, tabs, pre, post):
    shown, _, wm = tabs
    monkeypatch.setattr(chat, "_snapshot_all_scenes", lambda: {"A": []})
    monkeypatch.setattr(chat, "_snapshot_tabs", lambda: ({}, {"running": "B"}, {}))
    from mixar.modules.space_mixie_chat.core import undo_tab_guard
    repair, restore, notice = Mock(), Mock(), Mock()
    monkeypatch.setattr(undo_tab_guard, "repair_after_undo", repair)
    monkeypatch.setattr(chat, "_restore_all_scenes", restore)
    monkeypatch.setattr(chat, "_notice_if_agents_running", notice)
    pre(shown)
    post(shown)
    assert chat._saved_messages is chat._saved_view is chat._saved_runs is chat._saved_live is None
    repair.assert_not_called()
    restore.assert_not_called()
    notice.assert_not_called()
    wm.mixar_last_undo_restored = True
    pre(shown)
    post(shown)
    repair.assert_called_once()
    restore.assert_called_once()


@pytest.mark.parametrize("post", [history._on_undo, history._on_redo])
@pytest.mark.parametrize("early", [False, True], ids=["quiet", "before-edit"])
def test_refusal_preserves_history_and_pending_edits(monkeypatch, tabs, post, early):
    shown, other, wm = tabs
    prime, append = Mock(), Mock()
    monkeypatch.setattr(history, "get_scene_history_id", lambda scene: scene.name)
    timers = Mock()
    registered = set()
    timers.is_registered.side_effect = registered.__contains__
    timers.register.side_effect = lambda fn, **kw: registered.add(fn)
    monkeypatch.setattr(history.bpy, "app", SimpleNamespace(timers=timers), raising=False)
    monkeypatch.setattr(history, "_restore_keys", set())
    monkeypatch.setattr(history, "_restore_deadline", 0.0)
    monkeypatch.setattr(history, "_restore_all", False)
    monkeypatch.setattr(history, "_dirty_context_scene", False)
    now = 1.0
    monkeypatch.setattr(history, "time", SimpleNamespace(monotonic=lambda: now))
    live = Mock(return_value={11: shown, 22: other})
    monkeypatch.setattr(history, "_live_tabs", live)
    monkeypatch.setattr(history, "_prime_scene_baseline", prime)
    monkeypatch.setattr(history, "get_session_manager", Mock())
    monkeypatch.setattr(history, "should_capture", lambda *_: True)
    monkeypatch.setattr(history.store, "append_operation", append)
    monkeypatch.setattr(history, "_prev", {11: "a", 22: "b"})
    monkeypatch.setattr(history, "_dirty_scene_names", {11, 22})
    monkeypatch.setattr(history, "_dirty_scene_deadlines", {11: 1, 22: 2})
    post(shown)
    assert history._prev == {11: "a", 22: "b"}
    assert history._dirty_scene_names == {11, 22}
    assert history._dirty_scene_deadlines == {11: 1, 22: 2}
    prime.assert_not_called()
    append.assert_not_called()
    assert not history.restore_pending() and not registered
    live.assert_not_called()
    wm.mixar_last_undo_restored = True
    post(shown)
    append.assert_called_once()
    assert history._dirty_scene_names == {22}
    assert history._dirty_scene_deadlines == {22: 2}
    assert registered == {history._restore_tick, history._watch_input}
    now += history._RESTORE_QUIET_SECONDS / 2
    post(shown)
    assert append.call_count == 2
    assert timers.register.call_count == 2
    assert history._restore_keys == {11} and not history._restore_all
    now += history._RESTORE_QUIET_SECONDS * 0.75
    assert history._restore_tick() == pytest.approx(history._RESTORE_QUIET_SECONDS * 0.25)
    live.assert_not_called()
    prime.assert_not_called()
    assert history._prev == {11: "a", 22: "b"}
    if early:
        before_edit(SimpleNamespace(type="G", value="PRESS"))
        prime.assert_called_once_with(shown)
    now += 1
    assert history._restore_tick() is None
    assert not history.restore_pending()
    live.assert_called_once_with()
    prime.assert_called_once_with(shown)
    assert history._dirty_scene_names == {22}
    assert history._dirty_scene_deadlines == {22: 2}


def test_refusal_leaves_recent_output_available_for_real_undo(monkeypatch, tabs):
    shown, other, wm = tabs
    events = analytics_module.rejection_events
    monkeypatch.setattr(events, "_landings", [])
    monkeypatch.setattr(events, "capture", Mock())
    events.note_output_landed("agent", [other.session_uid])
    analytics_module._on_undo_post(shown)
    events.capture.assert_not_called()
    assert events.has_tracked_uids()
    wm.mixar_last_undo_restored = True
    analytics_module._on_undo_post(other)
    events.capture.assert_called_once()
    assert not events.has_tracked_uids()
