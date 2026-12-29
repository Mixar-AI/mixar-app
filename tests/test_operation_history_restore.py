# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Restored values replace pending edits before another manual capture."""

from pathlib import Path
import runpy
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from mixar.modules.operation_history.core import capture_service as history
from mixar.modules.operation_history.core import capture_snapshot, scene_key
from mixar.modules.operation_history.ui.operators.restore import before_edit
from mixar.modules.space_mixie_chat.constants import SessionState
from mixar.modules.space_mixie_chat.core import undo_guard


def test_burst_refreshes_belong_to_individual_walks():
    scenario = Path(__file__).parent / "qa/operation_history_undo_e2e.py"
    check = runpy.run_path(str(scenario))["check_refreshes"]

    def burst(first, last):
        return [dict(deadline=1.0, primes=first), dict(deadline=2.0, primes=last)]

    check(burst([], [1.5]))
    check(burst([1.0], [1.5]))
    check(burst([1.2], [2.2]))
    for walks in (burst([0.9], [1.5]), burst([1.1], []), burst([], []),
                  burst([1.0, 1.1], [1.5]), burst([], [2.0, 2.1]), burst([], [1.5])[1:]):
        with pytest.raises(AssertionError):
            check(walks)


class Timers(dict):
    def register(self, callback, *, first_interval):
        assert callback not in self
        self[callback] = first_interval

    is_registered = dict.__contains__
    unregister = dict.__delitem__

    def fire(self, callback):
        delay = callback()
        if delay is None:
            del self[callback]
        else:
            self[callback] = delay
        return delay


def obj(name):
    return NS(name=name, type="EMPTY", location=(0, 0, 0), rotation_euler=(0, 0, 0),
              scale=(1, 1, 1), material_slots=[])


def tab(uid, *names):
    return NS(session_uid=uid, name=str(uid), mixar_op_history_id="", objects=list(map(obj, names)))


@pytest.fixture
def run(monkeypatch):
    a, b = tab(1, "Old"), tab(2, "Other")
    wm = NS(operators=[], mixar_per_tab_undo=True, mixar_last_undo_document=False,
            mixar_last_undo_restored=True, windows=[])
    timers = Timers()
    app = NS(app=NS(timers=timers), data=NS(scenes=[a, b]), context=NS(window_manager=wm, scene=a))
    test = NS(a=a, b=b, wm=wm, timers=timers, data=app.data, now=1.0, rows=[], mode=SessionState.IDLE)
    monkeypatch.setattr(history, "bpy", app)
    monkeypatch.setattr(undo_guard, "bpy", app)
    monkeypatch.setattr(history, "time", NS(monotonic=lambda: test.now))
    monkeypatch.setattr(history, "_prev", {})
    monkeypatch.setattr(history, "_dirty_scene_names", set())
    monkeypatch.setattr(history, "_dirty_scene_deadlines", {})
    monkeypatch.setattr(history, "_dirty_context_scene", False)
    monkeypatch.setattr(history, "_restore_keys", set())
    monkeypatch.setattr(history, "_restore_all", False)
    monkeypatch.setattr(history, "_restore_deadline", 0.0)
    monkeypatch.setattr(history, "get_session_manager", lambda: NS(get_state=lambda s: test.mode))
    test.append = history.store.append_operation
    monkeypatch.setattr(history.store, "append_operation", test.rows.append)
    monkeypatch.setattr(scene_key, "_remembered", {})
    monkeypatch.setattr(scene_key, "_owners", {})
    history._prime_existing_scene_baselines()
    test.prime = Mock(wraps=history._prime_scene_baseline)
    monkeypatch.setattr(history, "_prime_scene_baseline", test.prime)
    return test


def test_presses_do_no_traversal_or_snapshot_release_and_refresh_once(run, monkeypatch):
    baseline = history._prev[1]
    sid = run.a.mixar_op_history_id
    history._mark_dirty_scene(run.a)
    with monkeypatch.context() as patch:
        patch.setattr(history, "_iter_scenes", lambda: pytest.fail("post enumerated tabs"))
        patch.setattr(history, "_prime_scene_baseline", lambda s: pytest.fail("post walked scene"))
        for i in range(8):
            run.a.mixar_op_history_id = ""
            (history._on_redo if i % 2 else history._on_undo)(run.a)
            assert run.a.mixar_op_history_id == sid
            assert history._prev[1] is baseline
            history._on_depsgraph(run.a, NS(id_type_updated=lambda _: pytest.fail("restore wave")))
            run.now += history._RESTORE_QUIET_SECONDS / 2
            assert run.timers.fire(history._restore_tick) > 0
    assert not history._dirty_scene_names
    assert [(r.label, r.op_idname) for r in run.rows] == [
        ("User: undo", "ed.undo"), ("User: redo", "ed.redo")] * 4
    assert all(r.session_id == sid for r in run.rows)
    run.a.objects = [obj("Restored")]
    run.now += 1
    assert run.timers.fire(history._restore_tick) is None
    run.prime.assert_called_once_with(run.a)
    assert history._drain() is None
    history._capture_scene(run.a)
    assert len(run.rows) == 8


@pytest.mark.parametrize("early", [True, False])
def test_first_edit_uses_restored_state_even_before_quiet(run, early):
    run.a.objects = [obj("Restored")]
    history._on_undo(run.a)
    if early:
        before_edit(NS(type="Z", value="PRESS", ctrl=True, alt=False))
        before_edit(NS(type="Z", value="RELEASE"))
        before_edit(NS(type="MOUSEMOVE", value="NOTHING"))
        run.prime.assert_not_called()
        before_edit(NS(type="G", value="PRESS"))
    else:
        run.now += 1
        run.timers.fire(history._restore_tick)
    run.prime.assert_called_once_with(run.a)
    run.a.objects[0].location = (3, 0, 0)
    history._on_depsgraph(run.a, NS(id_type_updated=lambda t: t == "OBJECT"))
    run.now += 1
    if early:
        assert run.timers.fire(history._restore_tick) is None
    assert run.timers.fire(history._drain) is None
    assert len(run.rows) == 2
    delta = run.rows[-1].scene_delta
    assert delta["modified"] == ["Restored"] and not delta["created"] and not delta["deleted"]
    assert delta["object_changes"]["Restored"]["fields"] == ["transform"]


def test_document_walk_covers_live_tabs_and_supersedes_old_dirt(run, monkeypatch):
    history._mark_dirty_scene(run.b)
    run.wm.mixar_last_undo_document = True
    with monkeypatch.context() as patch:
        patch.setattr(history, "_live_tabs", lambda: pytest.fail("post enumerated tabs"))
        history._on_undo(run.a)
        run.wm.mixar_last_undo_document = False
        history._on_redo(run.a)
    restored = tab(2, "Returned")
    extra = tab(3, "New")
    run.data.scenes = [run.a, restored, extra]
    history._prev[4] = object()
    run.now += 1
    assert run.timers.fire(history._drain) is None
    assert run.timers.fire(history._restore_tick) is None
    assert sorted(call.args[0].session_uid for call in run.prime.call_args_list) == [1, 2, 3]
    assert set(history._prev) == {1, 2, 3}
    assert list(history._prev[2]["objects"]) == ["Returned"]
    for scene in run.data.scenes:
        history._capture_scene(scene)
    assert len(run.rows) == 2
    restored.objects.clear()
    history._capture_scene(restored)
    assert run.rows[-1].scene_delta["deleted"] == ["Returned"]


def test_other_tab_keeps_pending_edit(run):
    run.b.objects.append(obj("Added"))
    history._mark_dirty_scene(run.b)
    history._on_undo(run.a)
    run.now += 1
    run.timers.fire(history._restore_tick)
    run.prime.assert_called_once_with(run.a)
    run.timers.fire(history._drain)
    assert run.rows[-1].session_id == run.b.mixar_op_history_id
    assert run.rows[-1].scene_delta["created"] == ["Added"]


def test_capture_off_refreshes_without_records_or_diff(run, monkeypatch):
    run.mode = SessionState.BUSY
    monkeypatch.setattr(history, "should_capture", lambda state, scene: state == SessionState.IDLE)
    history._on_undo(run.a)
    history._on_redo(run.a)
    run.now += 1
    run.timers.fire(history._restore_tick)
    run.prime.assert_called_once_with(run.a)
    run.a.objects = [obj("Agent")]
    with monkeypatch.context() as patch:
        patch.setattr(capture_snapshot.scene_diff, "diff_snapshots", lambda *args: pytest.fail("disabled"))
        history._capture_scene(run.a)
    run.mode = SessionState.IDLE
    history._capture_scene(run.a)
    assert not run.rows


def test_refused_walk_leaves_pending_edits_alone(run):
    run.wm.mixar_last_undo_restored = False
    history._mark_dirty_scene(run.a)
    history._on_undo(run.a)
    assert not history.restore_pending() and not run.rows
    assert history._dirty_scene_names == {1}


def test_load_cancels_queued_restore_and_primes_new_document(run, monkeypatch):
    history._on_undo(run.a)
    run.data.scenes = [tab(1, "Loaded")]
    monkeypatch.setattr(history.store, "reset_cache", lambda: None)
    history._on_load()
    assert not run.timers and not history.restore_pending()
    assert list(history._prev[1]["objects"]) == ["Loaded"]
    run.prime.assert_called_once_with(run.data.scenes[0])


@pytest.mark.parametrize("restore", [True, False])
def test_timer_yields_between_costly_tabs_and_stops_when_idle(run, restore, monkeypatch):
    if restore:
        run.wm.mixar_last_undo_document = True
        history._on_undo(run.a)
        timer, fn = history._restore_tick, "_prime_scene_baseline"
    else:
        for scene in run.data.scenes:
            history._mark_dirty_scene(scene)
        timer, fn = history._drain, "_capture_scene"
    seen = []

    def slow(scene):
        seen.append(scene.session_uid)
        run.now += history._DRAIN_BUDGET_SECONDS * 2

    monkeypatch.setattr(history, fn, slow)
    run.now += 1
    assert run.timers.fire(timer) == 0.0
    assert len(seen) == 1
    assert run.timers.fire(timer) is None
    assert sorted(seen) == [1, 2]
    monkeypatch.setattr(history, "_live_tabs", lambda: pytest.fail("idle tab scan"))
    assert timer() is None


def test_disabled_native_capture_advances_sparse_and_broad_values():
    from test_python_hot_paths import Snapshot, wave

    scene = tab(1)
    native = Snapshot()
    live = capture_snapshot.Baseline(scene, native)
    native.calls.clear()
    assert live.note(scene, wave(3))
    live, delta = live.drain(scene, compare=False)
    assert delta is None and live.overlay["A"]["loc"] == (3, 0, 0)
    assert not native.calls["history"]
    assert live.note(scene, wave(3))
    assert not live.drain(scene)[1]["modified"]
    native.materials["Red"] = 5
    live.broad = True
    live, delta = live.drain(scene, compare=False)
    assert delta is None and not native.calls["diff"] and not native.calls["materials"]
    native.materials["Red"] += 1
    live.broad = True
    assert live.drain(scene)[1]["material_changes"]["Red"]["nodes_delta"] == 1


def test_repeated_modifier_type_reads_schema_once_but_values_per_owner():
    class Fields:
        reads = 0

        def __iter__(self):
            self.reads += 1
            yield NS(identifier="width", is_readonly=False)

    fields = Fields()
    schema = NS(identifier="BevelModifier", properties=fields)
    scene = tab(1, "First", "Second")
    for i, owner in enumerate(scene.objects):
        owner.modifiers = [NS(bl_rna=schema, name="Bevel", type="BEVEL", width=i)]
    snapshot = capture_snapshot.scene_diff.snapshot_scene
    first = snapshot(scene)
    assert fields.reads == 1
    scene.objects[1].modifiers[0].width = 0
    delta = capture_snapshot.scene_diff.diff_snapshots(first, snapshot(scene))
    assert fields.reads == 2
    assert delta["modified"] == ["Second"]


def test_early_input_falls_back_to_timer_prime_if_observer_cannot_start(run):
    from contextlib import nullcontext

    fake = history.bpy
    fake.context.temp_override = lambda **kw: nullcontext()
    fake.ops = NS(mixar=NS(history_before_edit=lambda mode: {"CANCELLED"}))
    run.wm.windows = [NS(screen=True, modal_operators=[], scene=run.a)]
    history._on_undo(run.a)
    run.prime.assert_not_called()
    run.timers.fire(history._watch_input)
    run.prime.assert_called_once_with(run.a)
    assert not history.restore_pending()


def test_agent_query_sees_each_marker_before_refresh(run, monkeypatch, tmp_path):
    from mixar.modules.operation_history.core import store, tools

    monkeypatch.setenv(store.ENV_BASE_DIR, str(tmp_path))
    monkeypatch.setattr(store, "_schedule_cleanup_once_per_day", lambda: None)
    monkeypatch.setattr(store, "_seq_cache", {})
    monkeypatch.setattr(store, "append_operation", run.append)
    store.start_writer()
    try:
        for fn in (history._on_undo, history._on_redo):
            fn(run.a)
        result = tools.run_tool(run.a, "list_operations", {})
        assert [row["op_idname"] for row in result["operations"]] == ["ed.undo", "ed.redo"]
        run.prime.assert_not_called()
    finally:
        store.stop_writer()


def test_observer_is_installed_once_and_passes_through_the_first_edit(run, monkeypatch):
    from contextlib import nullcontext
    import sys
    from mixar.modules.operation_history.ui.operators import restore

    monkeypatch.setitem(sys.modules, "bpy", NS(types=NS(Operator=object)))
    namespace = runpy.run_path(restore.__file__, run_name=restore.__name__)
    observer = namespace["MIXAR_OT_history_before_edit"]()
    win = NS(screen=True, scene=run.a, modal_operators=[])
    run.wm.windows = [win, NS(screen=True, scene=run.b, modal_operators=[])]
    run.wm.modal_handler_add = lambda op: win.modal_operators.append(op) is None
    run.wm.event_timer_add = Mock(return_value=object())
    run.wm.event_timer_remove = Mock()
    context = history.bpy.context
    context.window = win
    context.temp_override = lambda **kw: nullcontext()
    invoke = Mock(side_effect=lambda mode: observer.invoke(context, None))
    history.bpy.ops = NS(mixar=NS(history_before_edit=invoke))
    for fn in (history._on_undo, history._on_redo):
        fn(run.a)
        run.timers.fire(history._watch_input)
    invoke.assert_called_once()
    run.prime.assert_not_called()
    assert observer.modal(context, NS(value="PRESS", type="Z", ctrl=True, alt=False)) == {"PASS_THROUGH"}
    run.prime.assert_not_called()
    assert observer.modal(context, NS(value="PRESS", type="LEFTMOUSE")) == {"CANCELLED", "PASS_THROUGH"}
    run.prime.assert_called_once_with(run.a)
    run.wm.event_timer_remove.assert_called_once_with(run.wm.event_timer_add.return_value)
