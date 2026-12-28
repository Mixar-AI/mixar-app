# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What an undo or redo must never do to the scene tabs.

Blender's memfile undo restores the whole document, including which scene
each window shows: the step was written while an agent script had the
window PINNED to its tab or to a worker lane scene, so a plain Ctrl-Z in the
user's tab moved them to the agent's tab, or into the lane itself, and a step
older than a tab's creation deleted the tab under its live run (2026-09-29
lab; the production crash of the same day sat on this path).

Two invariants, enforced around every undo and redo by ``undo_guard``:

1. **The view does not move.** Each window returns to the scene it showed
   before the undo when that scene still exists; a window left on a lane
   scene is moved to the user's tab, never left inside a workspace.
2. **No run outlives its tab silently.** A session whose scene vanished in the
   undo while its turn or run was open is cancelled on the backend and its
   executor turn ended, so it stops building (and billing) into nothing.
3. **A tab's live state is not document content.** The run flags and the
   session id a scene had before the walk are written back after it: a step
   written while the agent was BUSY must not turn a finished tab BUSY again
   (its own hold would then refuse its undo and redo for good).

Everything here takes plain arguments so it is testable without Blender;
``undo_guard`` passes the live ``bpy`` objects.
"""

from __future__ import annotations

from typing import Callable, Iterable

from mixar.config.logging_config import get_logger

from ..constants import SessionState, is_lane_scene

logger = get_logger(__name__)

_ACTIVE = (SessionState.BUSY, SessionState.MODIFYING, SessionState.AWAITING_INPUT)


def _slog(event: str, **kv) -> None:
    try:
        from mixar.modules.common.scenes_log import slog
        slog(event, None, **kv)
    except Exception:  # noqa: BLE001 — a log line never breaks undo
        pass


# -- Snapshots (undo_pre / redo_pre) ------------------------------------------


def snapshot_view(windows: Iterable) -> dict[int, str]:
    """Which real scene each window shows, by window index. Lanes are not
    recorded: a window on a lane has nowhere sensible to return to."""
    saved: dict[int, str] = {}
    for index, window in enumerate(windows):
        scene = getattr(window, "scene", None)
        if scene is None or is_lane_scene(scene):
            continue
        saved[index] = scene.name
    return saved


def snapshot_runs(scenes: Iterable, session) -> dict[str, str]:
    """Sessions with a live turn or an open run, mapped to their scene name."""
    live: dict[str, str] = {}
    for scene in scenes:
        if is_lane_scene(scene):
            continue
        sid = getattr(scene, "mixie_session_id", "") or ""
        if not sid:
            continue
        try:
            active = session.get_state(scene) in _ACTIVE or session.run_open(scene)
        except Exception:  # noqa: BLE001 — a scene mid-teardown
            continue
        if active:
            live[sid] = scene.name
    return live


# -- Repairs (undo_post / redo_post) ------------------------------------------


def restore_view(windows: Iterable, saved: dict[int, str], scenes_by_name: Callable[[str], object],
                 real_scenes: Iterable) -> list[tuple[int, str, str]]:
    """Put every window back on the scene it showed before the undo.

    A window whose saved scene is gone keeps its current scene unless that is
    a lane, in which case it goes to the first real scene. Returns the moves
    made as ``(window index, from, to)``.
    """
    moves: list[tuple[int, str, str]] = []
    fallback = next((s for s in real_scenes if not is_lane_scene(s)), None)
    for index, window in enumerate(windows):
        current = getattr(window, "scene", None)
        current_name = getattr(current, "name", "")
        target = None
        wanted = saved.get(index)
        if wanted:
            candidate = scenes_by_name(wanted)
            if candidate is not None and not is_lane_scene(candidate):
                target = candidate
        if target is None and (current is None or is_lane_scene(current)):
            target = fallback
        if target is None or target is current:
            continue
        try:
            window.scene = target
        except Exception:  # noqa: BLE001 — a window mid-teardown
            logger.debug("Could not restore window %d to %s", index, target.name, exc_info=True)
            continue
        moves.append((index, current_name, target.name))
        _slog("undo.view_restored", window=index, was=current_name, to=target.name,
              off_lane=bool(current is not None and is_lane_scene(current)))
    return moves


def cancel_orphaned_runs(saved_runs: dict[str, str], live_session_ids: Iterable[str],
                         cancel: Callable[[str], None], end_turn: Callable[[str], None]) -> list[str]:
    """Cancel every session that was running before the undo and has no scene
    after it. Returns the session ids cancelled."""
    alive = set(live_session_ids)
    orphaned: list[str] = []
    for sid, scene_name in saved_runs.items():
        if sid in alive:
            continue
        try:
            end_turn(sid)
        except Exception:  # noqa: BLE001
            logger.debug("Could not end the executor turn of %s", sid[:8], exc_info=True)
        try:
            cancel(sid)
        except Exception:  # noqa: BLE001
            logger.warning("Could not cancel the orphaned run of %s", sid[:8], exc_info=True)
        orphaned.append(sid)
        _slog("undo.orphaned_run", session_id=sid, scene=scene_name)
        logger.warning("Undo removed scene %r under its live run; session %s cancelled",
                       scene_name, sid[:8])
    return orphaned


# -- Live state (undo_pre / undo_post) -----------------------------------------

LIVE_PROPS = ("mixie_chat_state", "mixie_run_open", "mixie_run_id", "mixie_session_id",
              "mixie_checkpoint_session_id",
              # the signed-in identity a new tab inherits (scene_tab_ops.ACCOUNT_PROPS)
              "mixie_chat_user_id", "mixie_chat_credits", "mixie_chat_model")
"""A tab's connection truth, not document content. A memfile step is written
while the tab's agent is BUSY, so restoring the Scene datablock from it reads
that state back into a tab whose run is long over: the tab then reads BUSY with
no run, the per-tab hold refuses its undo and redo, and nothing flips it back
(bonkers campaign seed 2, 2026-09-30). The signed-in identity rides on the scene
too: a walk to a step older than the login emptied the header's email pill for
that tab (seed 6, seen live). The values a scene had the instant before the
walk are the truth; they are written back afterwards."""


RAW_LIVE_PROPS = ("mixar_tab_order", "mixar_scene_id")
"""Tab order and the ID assigned on first use have no undo step of their
own. Older steps must preserve both for the drawer and pending jobs."""


def snapshot_live_state(scenes: Iterable) -> dict[int, dict]:
    """The live props of every real scene, keyed by ``session_uid`` (stable
    across a memfile restore and a rename)."""
    saved: dict[int, dict] = {}
    for scene in scenes:
        if is_lane_scene(scene):
            continue
        uid = getattr(scene, "session_uid", None)
        if not uid:
            continue
        entry = {"name": getattr(scene, "name", "")}
        for prop in LIVE_PROPS:
            if hasattr(scene, prop):
                entry[prop] = getattr(scene, prop)
        for key in RAW_LIVE_PROPS:
            try:
                value = scene.get(key)
            except Exception:  # noqa: BLE001
                continue
            # Undo must not give a detached copy its original's ID back.
            if value is not None or key == "mixar_scene_id":
                entry["raw:" + key] = value
        saved[uid] = entry
    return saved


def restore_live_state(scenes: Iterable, saved: dict[int, dict], saved_runs: dict[str, str],
                       idle_value: str = "IDLE") -> list[tuple[str, str, object, object]]:
    """Write every scene's live props back to what they were before the walk.

    A scene the walk brought back (no snapshot: it was deleted before) has no
    live run by definition; when its restored state says an agent works, it is
    set idle unless a run of that session was live before the walk. Returns the
    changes made as ``(scene name, prop, from, to)``."""
    changes: list[tuple[str, str, object, object]] = []
    active = {"BUSY", "MODIFYING", "AWAITING_INPUT"}
    for scene in scenes:
        if is_lane_scene(scene):
            continue
        uid = getattr(scene, "session_uid", None)
        entry = saved.get(uid) if uid else None
        if entry is not None:
            wanted = {prop: entry[prop] for prop in LIVE_PROPS if prop in entry}
            for key in RAW_LIVE_PROPS:
                if "raw:" + key in entry:
                    wanted["raw:" + key] = entry["raw:" + key]
        else:
            state = getattr(scene, "mixie_chat_state", None)
            sid = getattr(scene, "mixie_session_id", "") or ""
            if state not in active or sid in saved_runs:
                continue
            wanted = {"mixie_chat_state": idle_value, "mixie_run_open": False}
        for prop, value in wanted.items():
            raw = prop.startswith("raw:")
            if raw:
                current = scene.get(prop[4:])
            elif not hasattr(scene, prop):
                continue
            else:
                current = getattr(scene, prop)
            if current == value:
                continue
            try:
                if raw and value is None:
                    del scene[prop[4:]]
                elif raw:
                    scene[prop[4:]] = value
                else:
                    setattr(scene, prop, value)
            except Exception:  # noqa: BLE001 — a scene mid-teardown
                logger.debug("Could not restore %s on %s", prop, getattr(scene, "name", "?"), exc_info=True)
                continue
            changes.append((getattr(scene, "name", ""), prop, current, value))
    for name, prop, was, now in changes:
        _slog("undo.live_state_restored", scene=name, prop=prop, was=str(was), to=str(now))
    return changes


# -- Wiring helpers for undo_guard --------------------------------------------


def live_session_ids(scenes: Iterable) -> list[str]:
    return [getattr(s, "mixie_session_id", "") or "" for s in scenes if not is_lane_scene(s)]


def repair_after_undo(saved_view: dict[int, str], saved_runs: dict[str, str],
                      saved_live: dict[int, dict] | None = None) -> None:
    """Apply both invariants against the live document. Main thread only."""
    import bpy

    windows = list(bpy.context.window_manager.windows)
    scenes = list(bpy.data.scenes)
    restore_view(windows, saved_view, bpy.data.scenes.get, scenes)
    if saved_live is not None:
        restore_live_state(scenes, saved_live, saved_runs or {})
    if not saved_runs:
        return
    from .executor import get_executor
    from ..ui.operators.session_ops import send_cancel_request_async

    cancel_orphaned_runs(saved_runs, live_session_ids(scenes),
                         lambda sid: send_cancel_request_async(sid, 'undo_removed_scene'),
                         get_executor().end_agent_turn)
