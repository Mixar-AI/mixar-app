# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Auto-resume of parked builds (P1-6) and the retry-continue sender (P1-5).

Both affordances ride ONE mechanism: the backend's deterministic continuation
path. A plain "continue" message makes classify_node skip re-planning and
re-run only the unfinished lanes (DONE tasks never repeat).

- P1-5: the "Retry failed tasks" chip (backend ``turn_actions``) clicks here.
- P1-6: on transport (re)connect, every idle scene with a saved session asks
  ``POST /agent/parked-turn``; the BACKEND decides whether the last turn is a
  park (dead Blender session, small open tail, no paused question). This
  module only detects, asks, and sends — it never invents a park, never
  answers a question, and never sends twice per app run.
"""

from __future__ import annotations

import threading

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import rpt_

logger = get_logger(__name__)

# Exact phrase the backend's deterministic continuation guard matches
# (mixar-backend modules/agent/framev2/continuation.py). Never reword.
CONTINUE_MESSAGE = "continue"

# Process-level one-shot guards (a transport flap must not re-ask or re-send).
_checked_sessions: set[str] = set()
_resumed_sessions: set[str] = set()
_lock = threading.Lock()


def claim_check(session_id: str) -> bool:
    """True the first time a session is asked about a park, per app run."""
    with _lock:
        if session_id in _checked_sessions:
            return False
        _checked_sessions.add(session_id)
        return True


def claim_resume(session_id: str) -> bool:
    """True the first time a session may auto-send its resume, per app run."""
    with _lock:
        if session_id in _resumed_sessions:
            return False
        _resumed_sessions.add(session_id)
        return True


def reset_guards() -> None:
    """Forget the one-shot state (logout / tests)."""
    with _lock:
        _checked_sessions.clear()
        _resumed_sessions.clear()


def fetch_parked_report(base_url: str, token: str, session_id: str, timeout: float = 15.0):
    """Read the parked-turn report over WS; failures never look like a park."""
    from mixar.modules.common.agent_rpc.client import request
    try:
        return request('parked_turn', {'session_id': session_id}, mutation=True, timeout=timeout)
    except Exception as exc:
        logger.debug('Parked-turn check unavailable: %s', exc)
        return None


def can_send_continue(scene) -> bool:
    """IDLE and no open run: a retry while a turn is live would race the
    running build."""
    from ..constants import SessionState
    from .session import get_session_manager

    session = get_session_manager()
    return session.get_state(scene) == SessionState.IDLE and not session.run_open(scene)


def send_continue(scene, text: str = CONTINUE_MESSAGE) -> bool:
    """Send the bare continuation message through the normal chat send path
    (full guards: state, connection, optimistic UI). IDLE-only by design.
    ``text`` replaces it for a caller that must say more (the crash restore
    tells the agent its scene came back from a save point).

    Callers inside a native click handler must NOT call this directly: the
    send can tear the island windows down, freeing the region that handler
    still holds. Defer it to a ``bpy.app.timers`` tick instead."""
    import bpy

    if not can_send_continue(scene):
        return False
    # The send operator reads context.scene: pin the parked tab's scene for
    # the call so a background tab resumes into ITS chat, then restore.
    window = getattr(bpy.context, "window", None) or next(iter(bpy.context.window_manager.windows), None)
    shown = getattr(window, "scene", None) if window is not None else None
    try:
        if window is not None and shown is not scene:
            window.scene = scene
        result = bpy.ops.mixie_chat.send_message(
            'EXEC_DEFAULT', message_override=text, preserve_composer=True,
        )
    except Exception as exc:
        logger.warning(f"[PARKED] continue send failed: {exc}")
        return False
    finally:
        if window is not None and shown is not None and window.scene is not shown:
            try:
                window.scene = shown
            except Exception:  # noqa: BLE001
                pass
    return result == {'FINISHED'}


def _fire_resume(scene_uid: int, session_id: str, open_count: int) -> None:
    """Recheck the current scene and chat before applying an asynchronous report."""
    import bpy

    from mixar.modules.session_recovery.runtime import BUBBLE_PREFIX
    from .session import get_session_manager

    scene = next((item for item in bpy.data.scenes if item.session_uid == scene_uid), None)
    if scene is None or get_session_manager().get_session_id(scene) != session_id:
        return
    if not can_send_continue(scene):
        return
    if any(message.bubble_id.startswith(BUBBLE_PREFIX) for message in scene.mixie_chat_messages):
        return  # The crash restore notice lets the user approve work on the saved scene.
    if not claim_resume(session_id):
        return
    notice = scene.mixie_chat_messages.add()
    notice.sender = 'AGENT'
    notice.text = (
        rpt_("Welcome back — resuming your unfinished build ({count} step left) from the "
             "last completed step.") if open_count == 1 else
        rpt_("Welcome back — resuming your unfinished build ({count} steps left) from the "
             "last completed step.")).format(count=open_count)
    if not send_continue(scene):
        fallback = scene.mixie_chat_messages.add()
        fallback.sender = 'AGENT'
        fallback.text = rpt_(
            "Couldn't resume automatically — press Enter on \"continue\" "
            "in the chat to pick the build back up."
        )


def schedule_after_connect(base_url: str) -> None:
    """Transport (re)connected: collect idle sessions on the main thread,
    ask the backend off-thread, auto-resume the first eligible park."""
    import bpy

    from ..constants import SessionState
    from .session import get_session_manager
    from .main_thread_executor import run_on_main_thread

    def _collect():
        try:
            from mixar.modules.auth.core.auth import get_access_token

            token = get_access_token() or ""
            if not token:
                return
            session = get_session_manager()
            candidates = []
            for sc in bpy.data.scenes:
                sid = session.get_session_id(sc)
                if not sid:
                    continue
                # An open run is live work, not a park.
                if session.get_state(sc) != SessionState.IDLE or session.run_open(sc):
                    continue
                if not claim_check(sid):
                    continue
                candidates.append((sc.session_uid, sid))
            if not candidates:
                return
            threading.Thread(
                target=_ask, args=(base_url, token, candidates),
                daemon=True,
            ).start()
        except Exception as exc:  # never break the connect path
            logger.debug(f"[PARKED] auto-resume skipped: {exc}")

    run_on_main_thread(_collect)


def _ask(base_url: str, token: str,
         candidates: list[tuple[int, str]]) -> None:
    from .main_thread_executor import run_on_main_thread

    for scene_uid, sid in candidates:
        report = fetch_parked_report(base_url, token, sid)
        if not report or not report.get("has_parked"):
            continue
        if not report.get("auto_eligible"):
            logger.info(
                f"[PARKED] {sid[:8]} parked tail "
                f"{report.get('open_count')} — left to the user"
            )
            continue
        open_count = int(report.get("open_count") or 1)
        run_on_main_thread(lambda uid=scene_uid, session_id=sid, count=open_count:
                           _fire_resume(uid, session_id, count))
