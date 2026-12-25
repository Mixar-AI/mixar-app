# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene routing and history archiving for agent scripts on the GUI main thread.

- A per-scene routing session (the user's main scene UUID or an
  ``agentlane:<parent>:<n>`` lane scene) MUST resolve to a scene: switch to
  it, execute, restore. The constant ``agent:<connection>`` / empty session
  follows the user's active window scene.
- The switch + execute + restore all happen within one timer tick, so the
  user sees no visual change.
- A real per-scene session with no matching scene is REJECTED (hard-fail),
  never run against whatever scene happens to be active.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import bpy

from mixar.config.logging_config import get_logger

from mixar.modules.common.scenes_log import slog

from ..constants import is_internal_scene, is_lane_scene, is_non_scene_routing_session

logger = get_logger(__name__)


# A tool can rename or remove scenes, and undo can invalidate their RNA wrappers.
# Only Blender's runtime identities cross the script call.
@dataclass
class _WindowScenes:
    session_id: str
    routing_window: int
    scene_uids: dict[int, int]
    nested: bool


# One entry per route/restore pair. A turn-end handler can itself route a mode
# change while a tool is running. Unpinned and refused routes own no windows.
_routes: list[Optional[_WindowScenes]] = []
_foreground_uid = 0
# Read by the backend's render template: a window screenshot while the pin has
# flipped window.scene without a redraw would show the previous scene's pixels.
ROUTE_SWITCHED_KEY = "mixie_route_switched"


def _user_scene(scene):
    return scene is not None and not is_lane_scene(scene) and not is_internal_scene(scene)


def _restore_target(uid, *, allow_private=False):
    """Resolve the original datablock even after a rename, or a surviving user tab."""
    fallback = tracked = None
    for scene in bpy.data.scenes:
        if scene.session_uid == uid and (allow_private or _user_scene(scene)):
            return scene
        if not _user_scene(scene):
            continue
        if scene.session_uid == _foreground_uid:
            tracked = scene
        if fallback is None:
            fallback = scene
    return tracked if tracked is not None else fallback


def resolve_user_foreground_scene():
    """The last user scene seen by an unpinned call, or a surviving user tab."""
    return _restore_target(_foreground_uid)


def _window():
    """The window whose ``scene`` pins a routed script: the context window, or
    the first window when a timer tick carries none. ``(window, kind)``."""
    win = getattr(bpy.context, "window", None)
    if win is not None:
        return win, "context"
    wm = getattr(bpy.context, "window_manager", None)
    windows = list(getattr(wm, "windows", None) or []) if wm is not None else []
    if windows:
        return windows[0], "borrowed"
    return None, "none"


def _set_route_switched(flag: bool) -> None:
    try:
        bpy.app.driver_namespace[ROUTE_SWITCHED_KEY] = bool(flag)
    except Exception:  # noqa: BLE001 — a missing namespace only loses the hint
        pass


def scenes_for_session(session_id: str) -> list:
    return [s for s in bpy.data.scenes if getattr(s, "mixie_session_id", "") == session_id]


def route_request(
    session_id: str, tool_name: str, request_id: str
) -> tuple[Optional[object], bool, Optional[str]]:
    """Resolve and switch to the target scene for a script.

    Returns ``(target_scene, did_switch, error)``. ``error`` is set (and no
    switch happens) when a per-scene session matches no scene, matches more
    than one, or cannot be pinned because no window exists. Each call must be
    paired with restore_after in a finally block, including rejected routes.
    """
    global _foreground_uid
    _routes.append(None)
    target_scene = None
    window, window_kind = _window()
    if not is_non_scene_routing_session(session_id):
        matches = scenes_for_session(session_id)
        if not matches:
            logger.warning(
                "No scene for session '%s' (tool %s, id %s) — rejecting script",
                session_id, tool_name, request_id,
            )
            slog("route.reject", None, session_id=session_id, reason="no_scene", tool=tool_name)
            return None, False, f"no scene for session {session_id}"
        if len(matches) > 1:
            names = ", ".join(s.name for s in matches)
            logger.warning(
                "Session '%s' matches %d scenes (%s) (tool %s, id %s) — rejecting script",
                session_id, len(matches), names, tool_name, request_id,
            )
            slog("route.reject", None, session_id=session_id, reason="ambiguous", scenes=names, tool=tool_name)
            return None, False, f"session {session_id} matches {len(matches)} scenes ({names}); refusing to guess"
        target_scene = matches[0]
    elif window is not None:
        active = window.scene
        if _user_scene(active):
            _foreground_uid = active.session_uid

    did_switch = False
    if target_scene is not None:
        current = window.scene if window is not None else getattr(bpy.context, "scene", None)
        if window is not None:
            windows = bpy.context.window_manager.windows
            _routes[-1] = _WindowScenes(
                session_id, window.as_pointer(),
                {w.as_pointer(): w.scene.session_uid for w in windows if w.scene is not None},
                any(route is not None for route in _routes[:-1]),
            )
        if current != target_scene:
            if window is None:
                slog("route.reject", target_scene, reason="no_window", tool=tool_name)
                return None, False, f"no window to pin scene {target_scene.name!r} for session {session_id}"
            did_switch = True
            window.scene = target_scene
            logger.debug(f"Switched to scene '{target_scene.name}' for script execution")
        # Every routed script leaves a dossier row, switched or not: the tab on
        # screen runs its own scripts without a flip, and that is worth seeing.
        slog("route.pin", target_scene, target=target_scene.name,
             was=getattr(current, "name", ""), switched=did_switch, window=window_kind, tool=tool_name)
    _set_route_switched(did_switch)
    return target_scene, did_switch, None


def _restore_windows(route):
    for window in bpy.context.window_manager.windows:
        pointer = window.as_pointer()
        uid = route.scene_uids.get(pointer)
        if uid is None or getattr(window.scene, 'session_uid', None) == uid:
            continue
        # An inner call can run while its parent is pinned to a worker scene.
        # A separate window may also be an intentional worker preview.
        scene = _restore_target(uid, allow_private=route.nested or pointer != route.routing_window)
        if scene is not None and window.scene != scene:
            window.scene = scene
            slog("route.restore", None, session_id=route.session_id, to=scene.name)


def restore_after(did_switch: bool) -> None:
    """Restore every changed window. did_switch only describes entry to the route."""
    route = _routes.pop() if _routes else None
    try:
        if route is not None:
            _restore_windows(route)
    finally:
        _set_route_switched(pin_restore_target() is not None)


def pin_restore_target():
    """The routing window's scene after restore, if *any* window needs a switch.

    Even a switch in a companion can free persistent render data. Release every
    displaced window before starting the preview, including when its source
    window already shows the right scene.
    """
    route = _routes[-1] if _routes else None
    if route is None:
        return None
    primary = None
    displaced = False
    for window in bpy.context.window_manager.windows:
        pointer = window.as_pointer()
        uid = route.scene_uids.get(pointer)
        if uid is not None and getattr(window.scene, "session_uid", None) != uid:
            displaced = True
        if pointer == route.routing_window:
            primary = window
    if not displaced:
        return None
    if primary is None:
        # The script may have closed its original window. The preview uses
        # the current context window (or borrows the first surviving one).
        primary, _ = _window()
    if primary is None:
        return None
    uid = route.scene_uids.get(primary.as_pointer())
    if uid is None or getattr(primary.scene, "session_uid", None) == uid:
        return primary.scene
    allow_private = route.nested or primary.as_pointer() != route.routing_window
    return _restore_target(uid, allow_private=allow_private)


def release_pin(reason: str) -> bool:
    """Restore the pinned window NOW, before the script ends; True if it did.

    A script that starts a native render job (the agent preview) calls this
    right before ``bpy.ops.render.render``. Switching ``window.scene`` runs
    ``ED_scene_change_update`` → ``ED_render_engine_changed`` →
    ``RE_FreePersistentData(nullptr)``, which frees every Render's engine that
    is not yet flagged ``RE_ENGINE_RENDERING``. A job thread that has created
    its engine but is still building the result (Cycles' Python
    ``update_render_passes``, which waits for the GIL this script holds) is in
    exactly that state, so the executor's restore after the script freed the
    engine under the render thread (crashes in ``RE_engine_render`` and
    ``DRW_render_check_grease_pencil``). Restored before the job exists, the
    switch frees nothing; the executor's own restore then finds the window
    already back and does nothing. See docs/render-job-contract.md.
    """
    if pin_restore_target() is None:
        return False
    route = _routes[-1]
    _restore_windows(route)
    # The renderer may now be starting on another thread. The matching
    # executor cleanup pops this entry without another native scene change.
    _routes[-1] = None
    _set_route_switched(False)
    slog("route.release", None, session_id=route.session_id, reason=reason)
    return True


def archive_history(
    tool_name: str, script: str, result_dict: dict, target_scene, request_id: str
) -> None:
    """Operation history: archive every agent script/tool execution (fail-soft)."""
    try:
        from mixar.modules.operation_history.constants import HISTORY_SCRIPT_MARKER, HISTORY_TOOLS
        from mixar.modules.operation_history.core import store as _op_store
        from mixar.modules.operation_history.core.record import build_agent_record
        from mixar.modules.operation_history.core.scene_key import get_scene_history_id
        if tool_name in HISTORY_TOOLS or HISTORY_SCRIPT_MARKER in script:
            return
        hist_scene = target_scene if target_scene is not None else (
            bpy.context.window.scene if bpy.context.window else None)
        hist_sid = get_scene_history_id(hist_scene)
        wm = getattr(bpy.context, "window_manager", None)
        iid = getattr(wm, "mixie_instance_id", "") if wm else ""
        _op_store.append_operation(
            build_agent_record(tool_name=tool_name, result_dict=result_dict,
                               session_id=hist_sid, instance_id=iid, request_id=request_id),
            script_text=script,
        )
        from mixar.modules.scribble_mark.core import feedback_context
        feedback_context.remember(hist_scene, result_dict)
    except Exception as exc:  # never break execution/response on history failure
        logger.debug("operation_history: failed to record agent op: %s", exc)


def _request_session_id(req) -> str:
    """The chat session a queued script belongs to: the agent context's chat
    session, else the routing key; a worker lane maps to its parent session
    (``mixar_workspace_main_session`` on the lane scene). Main thread only."""
    sid = str((req.agent_ctx or {}).get("chat_session_id") or req.session_id or "")
    if sid.startswith("agentlane:"):
        for scene in bpy.data.scenes:
            if getattr(scene, "mixie_session_id", "") == sid:
                parent = scene.get("mixar_workspace_main_session", "") if hasattr(scene, "get") else ""
                return str(parent or sid)
    return sid


def _request_save_point(reason: str) -> None:
    try:
        from mixar.modules.session_recovery.runtime import request_save_point
        request_save_point(reason)
    except Exception:  # noqa: BLE001 — never in the script path's way
        pass


def _note_output_landed() -> None:
    # Rejection-window tracking only — no event is emitted here (the backend
    # covers agent tool telemetry server-side).
    from mixar.modules.common.analytics import rejection_events
    rejection_events.note_output_landed("agent", None)
