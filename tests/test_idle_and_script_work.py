# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Work counts and effect boundaries for the live UI and agent fast paths."""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from mixar.modules.space_mixie_chat.core import executor_scene_state as state
from mixar.modules.space_mixie_chat.core.sandbox_validator import proves_no_scene_writes, transform_targets

MOVE = "bpy.data.objects['A'].location = (1, 2, 3)"


@pytest.mark.parametrize("extra", [
    "bpy = 3", "len = 1", "print = 'no'", "__builtins__ = {}",
    "x = {**{}}", "x = {**side_effect()}", "print((x := 1))",
    "print(f'{side_effect()}')", "@change()\ndef f(): pass",
    "x = bpy.data.objects[change()]", "print(len(bpy.data.objects[fn()]))",
    "print(*[callback()])", "x = [change() for a in ()]", "print('a', file=side_effect())",
    "a = bpy.data.objects['A']\na.location[mutate()] = 1",
    "bpy.data.objects['A'].location = (0, (y := 1), 2)",
    "bpy.data.objects['A'].location.x += side_effect()", "raise RuntimeError()",
])
def test_closed_effect_grammar(extra):
    assert not proves_no_scene_writes(ast.parse(extra))
    assert transform_targets(ast.parse(MOVE + "\n" + extra)) is None


@pytest.mark.parametrize("name", ["bpy", "print", "len"])
def test_original_alias_cannot_shadow_bound_names(name):
    assert transform_targets(ast.parse(f"{name} = bpy.data.objects['A']\n{MOVE}")) is None


def test_known_probe():
    assert proves_no_scene_writes(ast.parse("print(len(bpy.data.objects))\nx = {'s': [1]}"))


def target(**fields):
    return NS(location=[0, 0, 0], rotation_euler=[0]*3, scale=[1]*3, **fields)


@pytest.mark.parametrize("obj", [
    None, target(library=object()), target(override_library=object()), target(is_evaluated=True),
    target(mode="EDIT"), target(constraints=[object()]), target(animation_data=NS(drivers=[1])),
    target(animation_data=NS(action=object())),
])
def test_unproven_original_uses_complete_state(monkeypatch, obj):
    fake = NS(data=NS(libraries=[], objects={"A": obj} if obj else {}))
    monkeypatch.setattr(state, "bpy", fake)
    executor = NS(_capture_scene_state=lambda: "full")
    assert state.script_snapshot(executor, ast.parse(MOVE), True) == "full"


def test_children_keep_local_transforms_and_foreign_handler_edits_are_counted(monkeypatch):
    parent, child = target(), target()
    parent.children = [child]

    class Objects(dict):
        def __iter__(self):
            return iter(self.values())

    objects = Objects(A=parent, B=child)
    for name, obj in objects.items():
        obj.name, obj.type = name, "EMPTY"
    handlers = NS(depsgraph_update_post=[])
    fake = NS(data=NS(libraries=[], objects=objects, materials=[]), app=NS(handlers=handlers))
    monkeypatch.setattr(state, "bpy", fake)
    monkeypatch.setattr(state, "animation_fingerprint", lambda *a: None)
    executor = state.SceneStateMixin()
    tree = ast.parse(MOVE)
    before = state.script_snapshot(executor, tree, True)
    assert before["targets"] == {"A"}
    parent.location[0] += 1
    assert state.script_changes(executor, before)["modified"] == ["A"]

    def handler():
        child.location[2] += 1

    handlers.depsgraph_update_post.append(handler)
    before = state.script_snapshot(executor, tree, True)
    parent.location[0] += 1
    handler()
    assert set(state.script_changes(executor, before)["modified"]) == {"A", "B"}


class CountWrites(NS):
    def __setattr__(self, name, value):
        self.writes.append(name)
        super().__setattr__(name, value)


def test_no_redundant_chat_writes(monkeypatch):
    from mixar.modules.space_mixie_chat.core.session import SessionManager
    from mixar.modules.space_mixie_chat.constants import SessionState
    scene = CountWrites(writes=[], name='Tab', mixie_run_open=False, mixie_run_id="",
                        mixie_chat_state="IDLE", mixie_chat_cat_activity="",
                        mixie_chat_cat_activity_until="")
    monkeypatch.setattr(SessionManager, "_sync_active_scene", lambda *args: None)
    for _ in range(100):
        SessionManager.set_state(scene, SessionState.IDLE)
        SessionManager.set_run(scene, "", False)
    assert scene.writes == []


def test_training_result_never_follows_tab_and_noop_does_not_dirty():
    from mixar.modules.asset_search.core.training_runtime import save_result
    state = CountWrites(writes=[], needs_retraining=False, retraining_message="",
                        last_summary="previous", last_summary_success=True, last_trained_at="then")
    owner = NS(session_uid=1, mixie_asset_training=state, is_editable=True)
    other = NS(session_uid=2)
    save_result([other, owner], 1, True, "", "")
    save_result([other], 1, True, "lost owner", "now")
    assert state.writes == []
    for _ in range(10):
        save_result([other, owner], 1, True, "new", "now")
    assert state.writes == ["last_summary", "last_trained_at"]


def test_training_dormant_until_valid_login(monkeypatch):
    from mixar.modules.asset_search.core import auto_train as auto
    timers = []
    wm = NS(mixie_chat_is_logged_in=False)
    invoke = Mock()
    fake = NS(context=NS(window_manager=wm, window=None),
              app=NS(timers=NS(register=lambda cb, **kw: timers.append(cb))),
              ops=NS(mixie=NS(train_asset_model=invoke)))
    monkeypatch.setattr(auto, "bpy", fake)
    monkeypatch.setattr(auto, "_scheduled", False)
    monkeypatch.setattr(auto, "_waiting_for_login", False)
    auto.schedule_auto_train(allow_empty=True)
    assert timers.pop()() is None
    assert auto._waiting_for_login
    invoke.assert_not_called()
    wm.mixie_chat_is_logged_in = True
    wm.windows = []
    from mixar.modules.asset_search.core import library_enrollment
    monkeypatch.setattr(library_enrollment, "enrolled_names", lambda: {"current"})
    auto.resume_after_login()
    assert timers.pop()() is None
    invoke.assert_called_once_with(auto=True)


def test_idle_island_skips_every_redraw_after_initial_state():
    path = Path(__file__).parents[1] / "src/scripts/mixar/bootstrap/agent_bubble_module.py"
    fn = next(n for n in ast.parse(path.read_text()).body if getattr(n, "name", "") == "_streaming_redraw_tick")
    tag = Mock()
    scene = NS(session_uid=1, mixie_chat_state="OFFLINE")
    area = NS(type="AGENT_BUBBLE", tag_redraw=tag)
    wm = NS(windows=[NS(screen=NS(areas=[area]))])
    env = dict(sys=NS(modules={}), bpy=NS(context=NS(scene=scene, window_manager=wm)), _last_stream_state=None, drain_toast_wakeup=Mock(),
               _STREAMING_STATES={"BUSY"}, _STREAMING_TICK_BUSY=.1, _STREAMING_TICK_IDLE=.25)
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), 'exec'), env)
    for phase in ("OFFLINE", "BUSY", "OFFLINE"):
        scene.mixie_chat_state = phase
        for _ in range(10):
            env["_streaming_redraw_tick"]()
    assert tag.call_count == 12


def test_inactive_library_stops(monkeypatch):
    from mixar.modules.agent_bubble.ui.operators import generations_pump
    monkeypatch.setattr(generations_pump, 'bpy', NS(context=NS(window_manager=NS(mixar_bubble_tab='AGENT'))))
    assert generations_pump._tick() is None


def test_disabled_relay_sleeps_and_preference_change_restarts(monkeypatch):
    from mixar.modules.mcp_bridge.core import runtime
    timers = Mock()
    timers.is_registered.return_value = False
    monkeypatch.setattr(runtime, "bpy", NS(app=NS(timers=timers)))
    monkeypatch.setattr(runtime, "_tick", lambda: 1.0)
    monkeypatch.setattr(runtime, "_provisioned", False)
    monkeypatch.setattr(runtime, "_server", None)
    monkeypatch.setattr(runtime, "_failures", 0)
    monkeypatch.setattr(runtime, "enabled", lambda: False)
    assert runtime._service_tick() is None
    monkeypatch.setattr(runtime, "enabled", lambda: True)
    runtime.refresh()
    timers.register.assert_called_once_with(runtime._service_tick, first_interval=1.0, persistent=True)


@pytest.mark.parametrize("kind", ["moodboard", "scenes"])
def test_drawer_sleeps_and_is_rearmed_by_native_target(kind):
    root = Path(__file__).parents[1] / "src"
    scripts = root / "scripts/mixar/modules"
    source = (scripts / ("moodboard/ui/moodboard_drawer_props.py" if kind == "moodboard"
                         else "space_mixie_chat/ui/properties/scene_tabs_props.py")).read_text()
    handlers = [node for node in ast.parse(source).body if getattr(node, "name", "")
                in {"_wake_drawer", "_drawer_tick"}]
    wm = NS(**{f"mixar_{kind}_drawer_{key}": 0 for key in ("amount", "target")})
    timers = Mock()
    timers.is_registered.return_value = False
    env = dict(bpy=NS(context=NS(window_manager=wm), app=NS(timers=timers)))
    exec(compile(ast.Module(body=handlers, type_ignores=[]), "drawer", "exec"), env)
    assert env["_drawer_tick"]() is None
    env["_wake_drawer"]()
    timers.register.assert_called_once_with(env["_drawer_tick"], first_interval=0.0)
    native = root / f"source/blender/editors/space_view3d/view3d_{kind}_drawer_state.cc"
    assert "RNA_property_update(C, &wm_ptr, prop)" in native.read_text()
    assert "update=_wake_drawer" in source


def test_job_token_check_off_main_and_rechecks_login(monkeypatch, refresh_workers):
    import threading
    from mixar.modules.auth.core import auth
    from mixar.modules.common.job_queue.core import auth_watcher as watcher

    calls = []
    main = threading.get_ident()
    job = Mock()
    job.is_auth_paused.return_value = True
    monkeypatch.setattr(watcher, "_pending", None)
    monkeypatch.setattr(watcher, "all_queues", lambda: [job])
    monkeypatch.setattr(auth, "get_access_token", lambda: calls.append(threading.get_ident()) or "token")
    monkeypatch.setattr(auth, "_credential_generation", 2)
    assert watcher._tick() == .1
    assert watcher._pending[1].result(timeout=2) is True
    assert len(calls) == 1 and calls[0] != main
    monkeypatch.setattr(auth, "_credential_generation", 3)
    assert watcher._tick() == watcher.AUTH_RETRY_INTERVAL_S
    job.resume_after_auth.assert_not_called()
    assert watcher._tick() == .1
    assert watcher._pending[1].result(timeout=2) is True
    job.resume_after_auth.side_effect = lambda: setattr(job.is_auth_paused, 'return_value', False)
    assert watcher._tick() is None
    job.resume_after_auth.assert_called_once()


def test_repeated_search_keeps_rna_rows():
    from mixar.modules.asset_search.core.training_runtime import update_results
    row = CountWrites(writes=[], name="old", library="", score=0.0, blend_file="", asset_type="")
    scene = NS(search_results=[row])
    for _ in range(10):
        update_results(scene, [{"name": "current", "score": 0.7}])
    assert row.writes == ["name", "score"]
    assert scene.search_results[0] is row
