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
from ..constants import CAT_MATERIAL, CAT_OBJECT, CAT_UNDO
from . import store
from .record import build_manual_record, category_for_operator
from . import capture_snapshot
from . import scene_key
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
    try:
        sid = get_scene_history_id(scene)
        if sid:
            _prev[_key(scene, sid)] = capture_snapshot.prime(scene, bpy.app)
    except Exception as e:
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


def _names(names):
    names = list(names or [])
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return "{} and {}".format(names[0], names[1])
    return "{}, and {} others".format(names[0], len(names) - 1)


def _format_mesh_delta(mesh_delta):
    labels = (("vertices", "vertex", "vertices"), ("edges", "edge", "edges"),
              ("faces", "face", "faces"))
    parts = []
    for key, singular, plural in labels:
        value = int(mesh_delta.get(key, 0) or 0)
        if value:
            noun = singular if abs(value) == 1 else plural
            parts.append("{:+d} {}".format(value, noun))
    return ", ".join(parts)


def _mesh_change_label(delta):
    changes = delta.get("object_changes") or {}
    mesh_rows = []
    for name, info in changes.items():
        mesh_delta = (info or {}).get("mesh_delta") or {}
        if mesh_delta:
            mesh_rows.append((name, mesh_delta))
    if not mesh_rows:
        return None
    name, mesh_delta = mesh_rows[0]
    values = [int(v or 0) for v in mesh_delta.values()]
    all_positive = values and all(v >= 0 for v in values) and any(v > 0 for v in values)
    all_negative = values and all(v <= 0 for v in values) and any(v < 0 for v in values)
    detail = _format_mesh_delta(mesh_delta)
    suffix = " ({})".format(detail) if detail else ""
    extra = "" if len(mesh_rows) == 1 else " and {} others".format(len(mesh_rows) - 1)
    if all_positive:
        return "extruded or added mesh geometry to {}{}{}".format(name, extra, suffix)
    if all_negative:
        return "removed mesh geometry from {}{}{}".format(name, extra, suffix)
    return "edited mesh topology on {}{}{}".format(name, extra, suffix)


def _rename_label(delta):
    rows = delta.get("renamed") or []
    if not rows:
        return None
    first = rows[0]
    label = "renamed {} to {}".format(first.get("from"), first.get("to"))
    if len(rows) > 1:
        label += " and {} others".format(len(rows) - 1)
    return label


def _modifier_label(delta):
    changes = delta.get("object_changes") or {}
    rows = []
    for name, info in changes.items():
        fields = (info or {}).get("fields") or []
        if "modifiers" in fields:
            rows.append((name, info or {}))
    if not rows:
        return None
    name, info = rows[0]
    parts = []
    added = info.get("modifiers_added") or []
    removed = info.get("modifiers_removed") or []
    modified = info.get("modifiers_modified") or []
    if added:
        parts.append("added {}".format(_names(added)))
    if removed:
        parts.append("removed {}".format(_names(removed)))
    if modified:
        parts.append("changed {}".format(_names(modified)))
    detail = ", ".join(parts)
    suffix = " ({})".format(detail) if detail else ""
    extra = "" if len(rows) == 1 else " and {} others".format(len(rows) - 1)
    return "edited modifiers on {}{}{}".format(name, extra, suffix)


def _material_label(delta, mats):
    changes = delta.get("material_changes") or {}
    if changes:
        name = sorted(changes)[0]
        node_delta = int((changes[name] or {}).get("nodes_delta", 0) or 0)
        suffix = " ({:+d} node{})".format(node_delta, "" if abs(node_delta) == 1 else "s") if node_delta else ""
        extra = "" if len(changes) == 1 else " and {} others".format(len(changes) - 1)
        return "edited material {}{}{}".format(name, extra, suffix)
    return "edited material {}".format(_names(mats))


def _operator_label(idname, affected_objects):
    name = (idname or "").lower()
    target = _names(affected_objects)
    if name.startswith("transform.translate"):
        return "moved {}".format(target) if target else "moved objects"
    if name.startswith("transform.resize"):
        return "scaled {}".format(target) if target else "scaled objects"
    if name.startswith("transform.rotate"):
        return "rotated {}".format(target) if target else "rotated objects"
    if "extrude" in name:
        return "extruded {}".format(target) if target else "extruded mesh geometry"
    if name.startswith("object.delete"):
        return "deleted {}".format(target) if target else "deleted objects"
    if name.startswith("object.") and affected_objects:
        return "{} {}".format(name.replace("_", " "), target)
    if idname:
        return "{} {}".format(idname, target).strip()
    return "manual edit {}".format(target).strip()


def _record_delta(delta):
    out = {"created": delta["created"], "modified": delta["modified"],
           "deleted": delta["deleted"]}
    if delta.get("renamed"):
        out["renamed"] = delta["renamed"]
    if delta.get("object_changes"):
        out["object_changes"] = delta["object_changes"]
    for key in ("materials_created", "materials_modified", "materials_deleted",
                "material_changes"):
        if delta.get(key):
            out[key] = delta[key]
    return out


def _capture_scene(scene):
    sid = get_scene_history_id(scene)
    key = _key(scene, sid)
    snap, delta = capture_snapshot.capture(scene, bpy.app, _prev.get(key))
    _prev[key] = snap
    if delta is None or not should_capture(get_session_manager().get_state(scene), scene):
        return
    obj_changed = bool(delta["created"] or delta["modified"] or delta["deleted"])
    mats = sorted(set(delta.get("materials_created", []))
                  | set(delta.get("materials_modified", []))
                  | set(delta.get("materials_deleted", [])))
    if not (obj_changed or mats):
        return
    idname, ptr = _attribution()
    del ptr  # attribution pointer is not stable enough to use for deduplication.
    affected = {
        "objects": sorted(set(delta["created"]) | set(delta["modified"]) | set(delta["deleted"])),
        "materials": mats, "layers": [],
    }
    rename_label = _rename_label(delta)
    mesh_label = _mesh_change_label(delta)
    modifier_label = _modifier_label(delta)
    if obj_changed:
        category = CAT_OBJECT if (rename_label or mesh_label or modifier_label) else category_for_operator(idname)
        label = "User: {}".format(
            rename_label or mesh_label or modifier_label or _operator_label(idname, affected["objects"])
        )
    else:
        category = CAT_MATERIAL
        label = "User: {}".format(_material_label(delta, mats))
    store.append_operation(build_manual_record(
        scene_delta=_record_delta(delta),
        op_idname=idname, label=label, category=category,
        affected=affected, session_id=sid,
    ))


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

    for name in dirty_names:
        _dirty_scene_names.discard(name)
        _dirty_scene_deadlines.pop(name, None)
    if capture_context:
        _dirty_context_scene = False
        _dirty_context_deadline = 0.0

    scenes = []
    tabs = _live_tabs()
    for name in dirty_names:
        scene = tabs.get(name)
        if scene is not None:
            scenes.append(scene)
    if capture_context:
        scene = _context_scene()
        if scene is not None:
            scenes.append(scene)

    seen = set()
    for scene in scenes:
        key = _key(scene, getattr(scene, 'name', None)) or id(scene)
        if key in seen:
            continue
        seen.add(key)
        try:
            _capture_scene(scene)
        except Exception as e:
            logger.debug("operation_history capture tick failed: %s", e)
    return _TICK_SECONDS


def _record_undo(scene, idname, label):
    try:
        if not undo_restored(bpy):
            return
        sid = get_scene_history_id(scene)
        from ...space_mixie_chat.core.undo_guard import _last_walk_was_per_tab
        key = _key(scene, scene.name)
        targets = {key: scene}
        if isinstance(key, int) and not _last_walk_was_per_tab():
            targets.update(_live_tabs())
        for uid, tab in targets.items():
            _prev.pop(_key(tab, None), None)
            _prime_scene_baseline(tab)
            _dirty_scene_names.discard(uid)
            _dirty_scene_deadlines.pop(uid, None)
        if not should_capture(get_session_manager().get_state(scene), scene):
            return
        store.append_operation(build_manual_record(
            scene_delta=None, op_idname=idname, label=label, category=CAT_UNDO, session_id=sid))
    except Exception:
        pass


@persistent
def _on_undo(scene):
    _record_undo(scene, "ed.undo", "User: undo")


@persistent
def _on_redo(scene):
    _record_undo(scene, "ed.redo", "User: redo")


@persistent
def _on_load(*_args):
    global _dirty_context_scene, _dirty_context_deadline
    _dirty_context_scene = False
    _dirty_context_deadline = 0.0
    _dirty_scene_names.clear()
    _dirty_scene_deadlines.clear()
    _prev.clear()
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
    global _dirty_context_scene
    _dirty_scene_names.clear()
    _dirty_scene_deadlines.clear()
    _dirty_context_scene = False
    store.stop_writer()
    for getter, fn in _HANDLERS:
        hl = getter()
        if fn in hl:
            hl.remove(fn)
    _prev.clear()
    try:
        if bpy.app.timers.is_registered(_drain):
            bpy.app.timers.unregister(_drain)
    except Exception:
        pass
