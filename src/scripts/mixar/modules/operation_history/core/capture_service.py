# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Manual user-operation capture: depsgraph -> dirty scene queue -> timer drain.

The depsgraph handler retains bounded original values or flags a broad update.
The quiet timer diffs, attributes the change and hands the record to the writer.
Manual ops are recorded whenever the agent is NOT actively executing (so edits made before
any chat session — the common "I built this, now ask the agent" flow — are captured), and
keyed by the scene's persistent history id (not the chat session). Agent operations are
captured separately at the script executor, so the IDLE-vs-busy gate avoids double-counting.
"""

import threading
import time

import bpy
from bpy.app.handlers import persistent

from mixar.config.logging_config import get_logger
from mixar.modules.common.utils.undo import undo_restored

from ...space_mixie_chat.constants import SessionState
from ...space_mixie_chat.core.session import get_session_manager
from ..constants import CAT_UNDO
from . import capture_snapshot, scene_key, store
from .manual_record import manual_record
from .record import build_manual_record
from .scene_key import get_scene_history_id

logger = get_logger(__name__)

# Session states in which the agent itself is actively driving the scene; manual capture
# pauses only then. AWAITING_INPUT is a user-facing pause, so manual edits there are recorded.
_AGENT_ACTIVE = (SessionState.BUSY, SessionState.MODIFYING)

_dirty_scene_names = set()
_dirty_scene_deadlines: dict = {}
_dirty_context_scene = False
_dirty_context_deadline = 0.0
_prev: dict = {}          # session_uid -> last snapshot

# Blender can emit several depsgraph waves for one user action (asset paste/import,
# node-tree creation, linked-data resolution). Wait for a short quiet window so the
# operation is captured once as a complete diff instead of as partial records.
_CAPTURE_QUIET_SECONDS = 0.75
_TICK_SECONDS = 0.5
_MIN_TICK_SECONDS = 0.1
# Include the pause before keyboard auto-repeat starts in the same burst.
_RESTORE_QUIET_SECONDS = _CAPTURE_QUIET_SECONDS
_DRAIN_BUDGET_SECONDS = 0.008

# Leave the old values alive until the timer replaces them. Even releasing a
# detached snapshot can take time proportional to the number of objects.
_restore_keys = set()
_restore_all = False
_restore_deadline = 0.0


def should_capture(state, scene=None) -> bool:
    """Manual edits are captured whenever the agent is not driving the scene.

    Harness v3: a v3 run's worker-class tasks never drive the foreground
    except during the short typed commit, so while ``wm.mixie_v3_run_active``
    is set the BUSY / MODIFYING states do NOT suppress capture — the user
    keeps editing and every edit stays attributed to them. Capture pauses
    only for the publish window (source "agent_commit") and while a
    FOREGROUND-class task is bound, because then agent scripts ARE running
    live on this scene and would be misattributed to the user.
    """
    if state not in _AGENT_ACTIVE:
        return True
    try:
        from mixar.modules.common.agent_execution import bindings as _v3bind
        from mixar.modules.common.agent_execution import document as _v3doc
        if not _v3doc.run_active() or _v3doc.commit_in_progress():
            return False
        if scene is not None and (getattr(scene, "mixie_session_id", "") or ""):
            # Per tab: this scene's own run decides (parallel scenes).
            binding = _v3bind.live_binding_for_scene(scene)
            if binding is None:
                return False
            return _v3doc.foreground_tasks_active(binding.run_id) == 0
        return _v3doc.foreground_tasks_active() == 0
    except Exception:
        return False


def _key(scene, sid):
    return getattr(scene, "session_uid", None) or sid


@persistent
def _on_depsgraph(scene, depsgraph):
    if threading.current_thread() is not threading.main_thread():
        return
    if _awaiting_restore(scene):
        return
    baseline = _prev.get(_key(scene, None))
    try:
        if not any(depsgraph.id_type_updated(t) for t in (
                'OBJECT', 'SCENE', 'MESH', 'MATERIAL', 'NODETREE', 'COLLECTION', 'WORLD')):
            return
        if isinstance(baseline, capture_snapshot.Baseline) and not baseline.note(scene, depsgraph):
            return
    except Exception:
        if isinstance(baseline, capture_snapshot.Baseline):
            baseline.broad = True
    _mark_dirty_scene(scene)


@persistent
def _on_frame(scene, *_args):
    if threading.current_thread() is not threading.main_thread():
        return
    if _awaiting_restore(scene):
        return
    baseline = _prev.get(_key(scene, None))
    if isinstance(baseline, capture_snapshot.Baseline):
        baseline.broad = True


def _drain():
    interval = _capture_tick()
    return interval if _dirty_scene_names or _dirty_context_scene else None


def _mark_dirty_scene(scene):
    global _dirty_context_scene, _dirty_context_deadline
    if not bpy.app.timers.is_registered(_drain):
        bpy.app.timers.register(_drain, first_interval=_CAPTURE_QUIET_SECONDS)
    deadline = time.monotonic() + _CAPTURE_QUIET_SECONDS
    if scene is None:
        try:
            scene = getattr(bpy.context, 'scene', None)
        except Exception:
            scene = None
    name = _key(scene, getattr(scene, 'name', None))
    if name:
        _dirty_scene_names.add(name)
        _dirty_scene_deadlines[name] = deadline
    else:
        _dirty_context_scene = True
        _dirty_context_deadline = deadline


def _context_scene():
    try:
        return getattr(bpy.context, 'scene', None)
    except Exception:
        return None


def _iter_scenes():
    try:
        scenes = getattr(getattr(bpy, 'data', None), 'scenes', None)
    except Exception:
        scenes = None
    if scenes is None:
        scene = _context_scene()
        return [scene] if scene is not None else []
    try:
        from mixar.modules.common.render_coordinator.constants import is_internal_scene
        if isinstance(scenes, dict):
            scenes = scenes.values()
        return [scene for scene in scenes if scene is not None and not is_internal_scene(scene)]
    except Exception:
        scene = _context_scene()
        return [scene] if scene is not None else []


def _prime_scene_baseline(scene):
    key = None
    try:
        key = _key(scene, None)
        sid = get_scene_history_id(scene)
        if sid:
            key = key or sid
            _prev[key] = capture_snapshot.prime(scene, bpy.app)
    except Exception as e:
        _prev.pop(key, None)
        logger.debug("operation_history baseline prime failed: %s", e)


def _prime_existing_scene_baselines():
    for scene in _iter_scenes():
        _prime_scene_baseline(scene)


def _live_tabs():
    tabs = {_key(scene, scene.name): scene for scene in _iter_scenes()}
    for uid in tuple(_prev):
        if isinstance(uid, int) and uid not in tabs:
            del _prev[uid]
    return tabs


def _attribution():
    try:
        wm = getattr(bpy.context, 'window_manager', None)
        if wm and len(wm.operators):
            op = wm.operators[-1]
            return op.bl_idname, str(op.as_pointer())
    except Exception:
        pass
    return None, None


def _capture_scene(scene):
    if _awaiting_restore(scene):
        return
    sid = get_scene_history_id(scene)
    key = _key(scene, sid)
    enabled = should_capture(get_session_manager().get_state(scene), scene)
    snap, delta = capture_snapshot.capture(scene, bpy.app, _prev.get(key), compare=enabled)
    _prev[key] = snap
    if delta is None:
        return
    record = manual_record(delta, sid, _attribution)
    if record is not None:
        store.append_operation(record)


def _capture_tick():
    global _dirty_context_scene, _dirty_context_deadline
    if not _dirty_scene_names and not _dirty_context_scene:
        return _TICK_SECONDS

    now = time.monotonic()
    dirty_names = []
    for name in sorted(_dirty_scene_names, key=str):
        if _dirty_scene_deadlines.get(name, 0.0) <= now:
            dirty_names.append(name)

    capture_context = _dirty_context_scene and _dirty_context_deadline <= now
    if not dirty_names and not capture_context:
        next_deadlines = [
            _dirty_scene_deadlines.get(name, now) for name in _dirty_scene_names
        ]
        if _dirty_context_scene:
            next_deadlines.append(_dirty_context_deadline)
        if next_deadlines:
            wait = max(_MIN_TICK_SECONDS, min(next_deadlines) - now)
            return min(_TICK_SECONDS, wait)
        return _TICK_SECONDS

    tabs = _live_tabs()
    if capture_context:
        dirty_names.append(None)

    seen = set()
    for name in dirty_names:
        if seen and time.monotonic() - now >= _DRAIN_BUDGET_SECONDS:
            return 0.0
        if name is None:
            _dirty_context_scene = False
            _dirty_context_deadline = 0.0
            scene = _context_scene()
        else:
            _dirty_scene_names.discard(name)
            _dirty_scene_deadlines.pop(name, None)
            scene = tabs.get(name)
        if scene is None or _awaiting_restore(scene):
            continue
        key = _key(scene, getattr(scene, 'name', None)) or id(scene)
        if key in seen:
            continue
        seen.add(key)
        try:
            _capture_scene(scene)
        except Exception as e:
            logger.debug("operation_history capture tick failed: %s", e)
    return _TICK_SECONDS


def _awaiting_restore(scene):
    if _restore_all or not _restore_keys:
        return _restore_all
    return _key(scene, getattr(scene, "name", None)) in _restore_keys


def restore_pending():
    return _restore_all or bool(_restore_keys)


def _watch_input():
    """Undo breaks event dispatch. Arm the observer before dispatch resumes."""
    if not restore_pending():
        return
    try:
        for window in bpy.context.window_manager.windows:
            if not window.screen or not _awaiting_restore(window.scene):
                continue
            if any(op.bl_idname in {"MIXAR_OT_history_before_edit", "mixar.history_before_edit"}
                   for op in window.modal_operators):
                continue
            with bpy.context.temp_override(window=window):
                if 'RUNNING_MODAL' not in bpy.ops.mixar.history_before_edit('INVOKE_DEFAULT'):
                    refresh_restored()
                    return
    except Exception as e:
        logger.debug("operation_history input observer unavailable: %s", e)
        refresh_restored()


def refresh_restored(*, budget=None):
    """Resolve live UIDs only after the walk. No pre-walk RNA survives here."""
    global _restore_all
    if not restore_pending():
        return
    start = time.monotonic()
    tabs = _live_tabs()
    if _restore_all:
        _restore_keys.update(tabs)
        _restore_all = False
    while _restore_keys:
        uid = _restore_keys.pop()
        _dirty_scene_names.discard(uid)
        _dirty_scene_deadlines.pop(uid, None)
        scene = tabs.get(uid)
        if scene is not None:
            _prime_scene_baseline(scene)
        if budget is not None and time.monotonic() - start >= budget:
            break


def _restore_tick():
    if not restore_pending():
        return None
    wait = _restore_deadline - time.monotonic()
    if wait > 0:
        return wait
    refresh_restored(budget=_DRAIN_BUDGET_SECONDS)
    return 0.0 if restore_pending() else None


def _queue_restore(scene):
    global _restore_all, _restore_deadline, _dirty_context_scene
    from ...space_mixie_chat.core.undo_guard import _last_walk_was_per_tab

    key = _key(scene, getattr(scene, "name", None))
    _restore_keys.add(key)
    if not _last_walk_was_per_tab():
        _restore_all = True
    if _restore_all or (_dirty_context_scene and _key(_context_scene(), None) == key):
        _dirty_context_scene = False
    _dirty_scene_names.discard(key)
    _dirty_scene_deadlines.pop(key, None)
    _restore_deadline = time.monotonic() + _RESTORE_QUIET_SECONDS
    timers = bpy.app.timers
    if not timers.is_registered(_restore_tick):
        timers.register(_restore_tick, first_interval=_RESTORE_QUIET_SECONDS)
    if not timers.is_registered(_watch_input):
        timers.register(_watch_input, first_interval=0.0)


def _record_undo(scene, idname, label):
    try:
        if not undo_restored(bpy):
            return
        try:
            _queue_restore(scene)
        except Exception as e:
            logger.debug("operation_history restore scheduling failed: %s", e)
        sid = get_scene_history_id(scene)
        if not should_capture(get_session_manager().get_state(scene), scene):
            return
        store.append_operation(build_manual_record(
            scene_delta=None, op_idname=idname, label=label, category=CAT_UNDO, session_id=sid))
    except Exception as e:
        logger.debug("operation_history walk failed: %s", e)


@persistent
def _on_undo(scene):
    _record_undo(scene, "ed.undo", "User: undo")


@persistent
def _on_redo(scene):
    _record_undo(scene, "ed.redo", "User: redo")


def _reset_capture():
    global _dirty_context_scene, _dirty_context_deadline, _restore_all
    _restore_all = False
    _restore_keys.clear()
    _dirty_context_scene = False
    _dirty_context_deadline = 0.0
    _dirty_scene_names.clear()
    _dirty_scene_deadlines.clear()
    _prev.clear()
    for callback in (_drain, _restore_tick, _watch_input):
        try:
            if bpy.app.timers.is_registered(callback):
                bpy.app.timers.unregister(callback)
        except Exception:
            pass


@persistent
def _on_load(*_args):
    _reset_capture()
    store.reset_cache()
    scene_key.forget_all()
    _prime_existing_scene_baselines()


_HANDLERS = (
    (lambda: bpy.app.handlers.depsgraph_update_post, _on_depsgraph),
    (lambda: bpy.app.handlers.frame_change_post, _on_frame),
    (lambda: bpy.app.handlers.undo_post, _on_undo),
    (lambda: bpy.app.handlers.redo_post, _on_redo),
    (lambda: bpy.app.handlers.load_post, _on_load),
)


def register():
    store.start_writer()
    for getter, fn in _HANDLERS:
        hl = getter()
        if fn not in hl:
            hl.append(fn)
    _prime_existing_scene_baselines()


def unregister():
    _reset_capture()
    store.stop_writer()
    for getter, fn in _HANDLERS:
        hl = getter()
        if fn in hl:
            hl.remove(fn)
