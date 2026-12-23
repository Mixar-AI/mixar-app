# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Work counts at the Python/native boundary, with no wall-clock assertions."""
from collections import Counter, deque
from pathlib import Path
import threading
from types import SimpleNamespace as NS

from mixar.modules.operation_history.core import capture_snapshot, store
from mixar.modules.common import main_thread_inbox as inbox


class Snapshot:
    """Model the immutable native token without exposing a scene.objects iterator."""

    def __init__(self):
        self.calls = Counter()
        self.rows = {"A": (71, 1, 0, (0, 0, 0), (0, 0, 0), (1, 1, 1), (8, 12, 6), 0)}
        self.materials = {"Red": 2}

    def __call__(self, op, uid=0, token=None, other=None):
        self.calls[op] += 1
        if op == "selection":
            return other.selection
        if op == "history":
            return (dict(self.rows), dict(self.materials)), []
        if op == "row":
            return token[0].get(other)
        if op == "diff":
            return {k: v for k, v in token[0].items() if v != other[0].get(k)}
        assert op == "materials"
        return token[1]


def wave(x, *, select=False, uid=71, material=False):
    obj = NS(name="A", session_uid=uid, mode="OBJECT", bl_rna=NS(identifier="Object"),
             modifiers=[], material_slots=[], location=(x, 0, 0), rotation_euler=(0, 0, 0), scale=(1, 1, 1))
    update = NS(id=NS(original=obj, selection=select), is_updated_geometry=False,
                is_updated_shading=False, is_updated_transform=not select)
    return NS(updates=[update], id_type_updated=lambda t: material and t == "MATERIAL")


def test_selection_and_move_do_not_visit_other_owners():
    native = Snapshot()
    native.rows.update({str(i): None for i in range(30000)})
    scene = NS(session_uid=44)
    base = capture_snapshot.Baseline(scene, native)
    native.calls.clear()
    assert not base.note(scene, wave(0, select=True))
    assert native.calls == {"selection": 1}
    assert base.note(scene, wave(1))
    assert base.note(scene, wave(2))
    base, delta = base.drain(scene)
    assert native.calls == {"selection": 3, "row": 3}
    assert delta["modified"] == ["A"]
    assert delta["object_changes"]["A"]["fields"] == ["transform"]
    assert base.note(scene, wave(2))
    assert not base.drain(scene)[1]["modified"]
    assert not native.calls["history"]


def test_broad_reconciliation_includes_return_to_baseline_and_material_only_edits():
    native = Snapshot()
    scene = NS(session_uid=4)
    base = capture_snapshot.Baseline(scene, native)
    base.note(scene, wave(4))
    base, _ = base.drain(scene)
    native.materials["Red"] = 3
    assert base.note(scene, wave(0, material=True))
    assert not base.note(scene, wave(0, select=True))  # keep the original deadline
    assert base.broad  # cannot downgrade a broad invalidation
    base, delta = base.drain(scene)
    assert delta["modified"] == ["A"]
    assert delta["material_changes"]["Red"]["nodes_delta"] == 1
    assert base.note(scene, wave(1, uid=101)) and base.broad
    native.rows["B"] = native.rows.pop("A")
    _, delta = base.drain(scene)
    assert delta["renamed"] == [{"from": "A", "to": "B"}]


def test_history_writer_order_and_torn_tail(tmp_path, monkeypatch):
    monkeypatch.setenv(store.ENV_BASE_DIR, str(tmp_path))
    monkeypatch.setattr(store, "_schedule_cleanup_once_per_day", lambda: None)
    monkeypatch.setattr(store, "_seq_cache", {})
    store._ensure_dirs("tab")
    Path(store._ops_path("tab")).write_bytes(b'{"seq":8}\n{"broken":"\xff')
    threads = []
    append = store._append

    def collect(*args):
        threads.append(threading.current_thread())
        return append(*args)

    monkeypatch.setattr(store, "_append", collect)
    store.start_writer()
    try:
        store.record_operation("tab", "A")
        store.reset_cache()
        store.record_operation("tab", "B")
        rows = store.read_operations("tab")
        assert sorted(r["seq"] for r in rows) == [8, 9, 10]
        assert {r["seq"]: r.get("label") for r in rows} == {8: None, 9: "A", 10: "B"}
        assert len(threads) == 2 and threads[0] is threads[1] is not threading.main_thread()
    finally:
        store.stop_writer()


def test_worker_wake_and_reload_discard(monkeypatch):
    signals, calls = [], []
    monkeypatch.setattr(inbox, "_callbacks", deque())
    monkeypatch.setattr(inbox, "_signal", lambda: signals.append(threading.current_thread()))
    worker = threading.Thread(target=lambda: inbox.post(lambda: calls.append(threading.current_thread())))
    worker.start()
    worker.join()
    assert signals == [worker] and not calls
    inbox._drain()
    assert calls == [threading.main_thread()]
    inbox.post(lambda: calls.append("expired"))
    inbox.clear()
    inbox._drain()
    assert len(calls) == 1


def test_http_processor_keeps_timer_identity_and_sleeps(monkeypatch):
    from mixar.modules.common.api import processor as api
    timers = []
    registry = NS(is_registered=lambda cb: any(cb is t for t in timers),
                  register=lambda cb, **kw: timers.append(cb), unregister=timers.remove)
    monkeypatch.setattr(api, "bpy", NS(app=NS(timers=registry)))
    monkeypatch.setattr(api.APIQueueProcessor, "_instance", None)
    processor = api.APIQueueProcessor()
    from mixar.modules.common.api.request_queue import RequestQueues
    monkeypatch.setattr(inbox, "_callbacks", deque())
    monkeypatch.setattr(inbox, "_signal", lambda: None)
    monkeypatch.setattr(RequestQueues, "_instance", None)
    processor._queues = RequestQueues()
    for _ in range(100):
        processor.start(poll_interval=0.05)
    assert len(timers) == 1 and processor.is_processing
    assert timers.pop()() is None
    worker = threading.Thread(target=lambda: processor._queues.register_callback(timeout=10))
    worker.start()
    worker.join()
    assert not timers
    inbox._drain()
    assert timers[0]() == 0.05
    processor.stop()
    assert not timers


def test_native_object_diff_only_fingerprints_complex_owners(monkeypatch):
    from mixar.modules.space_mixie_chat.core import executor_scene_state as state

    seen = []
    monkeypatch.setattr(state, "animation_fingerprint", lambda obj, cache: seen.append(obj.name) or "action")
    snapshot = Snapshot()
    before = snapshot.rows["A"]
    after = (*before[:-1], 1)
    tokens = iter([(({"A": before}, {}), []), (({"A": after}, {}), [NS(name="A")])])

    def native(op, *args):
        return next(tokens) if op == "agent" else snapshot(op, *args)

    diff = state.SceneStateMixin()._detect_changes(state._native_state(native), state._native_state(native))
    assert diff == {"created": [], "modified": ["A"], "deleted": []}
    assert seen == ["A"]


def test_literal_transform_only_reads_named_original_before_and_after(monkeypatch):
    import ast
    from mixar.modules.space_mixie_chat.core import executor_scene_state as state
    from mixar.modules.space_mixie_chat.core.sandbox_validator import transform_targets
    obj = NS(location=[0, 0, 0], rotation_euler=[0, 0, 0], scale=[1, 1, 1])
    reads = []

    class Objects:
        def __getitem__(self, name):
            assert name == "A"
            reads.append(name)
            return obj

    data = NS(objects=Objects(), libraries=[])
    monkeypatch.setattr(state, "bpy", NS(data=data))
    executor = state.SceneStateMixin()
    monkeypatch.setattr(executor, "_capture_scene_state", lambda: 42)
    script = "import bpy\na = bpy.data.objects['A']\na.location.x += 1\na.scale = (1, 2, -3)"
    before = state.script_snapshot(executor, ast.parse(script), True)
    obj.location[0] += 1
    assert state.script_changes(executor, before)["modified"] == ["A"]
    assert reads == ["A", "A"]
    data.libraries.append("linked.blend")
    assert state.script_snapshot(executor, ast.parse(script), True) == 42
    for extra in ("a.location.x += fn()", "a.data.vertices.add(3)", "a.name = 'B'",
                  "a = bpy.context.active_object", "a['x'] = 3", "bpy = a", "bpy.ops.ed.undo()"):
        assert transform_targets(ast.parse(script + "\n" + extra)) is None


def test_ui_control_sleeps_without_a_lease_and_rearms(monkeypatch):
    from mixar.modules.common.ui_control.core import service
    import queue
    timers = []
    registry = NS(is_registered=lambda cb: cb in timers,
                  register=lambda cb, **kw: timers.append(cb))
    monkeypatch.setattr(service, "bpy", NS(app=NS(timers=registry)))
    monkeypatch.setattr(service, "_registered", True)
    monkeypatch.setattr(service, "_queue", queue.Queue())
    monkeypatch.setattr(service, "_active", None)
    monkeypatch.setattr(inbox, "_callbacks", deque())
    monkeypatch.setattr(inbox, "_signal", lambda: None)
    monkeypatch.setattr(service.ownership, "active", lambda: False)
    assert service._pump() is None
    service._wake()
    service._wake()
    assert not timers
    inbox._drain()
    assert timers == [service._pump]
    monkeypatch.setattr(service.ownership, "active", lambda: True)
    assert service._pump() == 0.05


def test_no_rewrite_on_save_when_schema_is_current(monkeypatch):
    from mixar.modules.common.versioning import handlers
    stamp = list(handlers.MIXAR_PY_VERSION)
    scenes = [{"_mixar_file_version": stamp}, {}]
    monkeypatch.setattr(handlers, "bpy", NS(data=NS(scenes=scenes)))
    handlers._on_save_pre()
    assert scenes[0]["_mixar_file_version"] is stamp
    assert scenes[1]["_mixar_file_version"] == stamp


def test_failed_append_cannot_overwrite_an_orphan_script(tmp_path, monkeypatch):
    from mixar.modules.operation_history.core.record import build_agent_record
    monkeypatch.setenv(store.ENV_BASE_DIR, str(tmp_path))
    monkeypatch.setattr(store, "_schedule_cleanup_once_per_day", lambda: None)
    monkeypatch.setattr(store, "_seq_cache", {})
    folder = Path(store._ensure_dirs("tab")) / store.SCRIPTS_SUBDIR
    orphan = folder / "0001_tool.py"
    orphan.write_text("previous")
    record = build_agent_record(tool_name="tool", session_id="tab", result_dict={"success": True})
    store.append_operation(record, script_text="current")
    assert store.read_script("tab", seq=1) == "current"
    assert orphan.read_text() == "previous"


def test_dirty_scene_uid_survives_rename_and_does_not_follow_name_reuse(monkeypatch):
    from mixar.modules.operation_history.core import capture_service as capture
    old = NS(name="Tab", session_uid=31)
    replacement = NS(name="Tab", session_uid=44)
    timers = NS(is_registered=lambda fn: True)
    app = NS(app=NS(timers=timers), data=NS(scenes=[old, replacement]))
    monkeypatch.setattr(capture, "bpy", app)
    monkeypatch.setattr(capture, "_dirty_scene_names", set())
    monkeypatch.setattr(capture, "_dirty_scene_deadlines", {})
    monkeypatch.setattr(capture, "_dirty_context_scene", False)
    monkeypatch.setattr(capture, "_prev", {31: object(), 7: object()})
    monkeypatch.setattr(capture, "_CAPTURE_QUIET_SECONDS", 0)
    seen = []
    monkeypatch.setattr(capture, "_capture_scene", lambda scene: seen.append(scene.session_uid))
    capture._mark_dirty_scene(old)
    old.name = "Moved"
    assert capture._drain() is None
    assert seen == [31] and set(capture._prev) == {31}
    capture._mark_dirty_scene(old)
    app.data.scenes = [replacement]
    assert capture._drain() is None
    assert seen == [31] and not capture._prev
