# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
File load handlers for Mixie Chat agent session cleanup.

Registers a bpy.app.handlers.load_pre handler that aborts any running
agent session when a new file is opened. This prevents agent tasks from
the previous file from continuing to execute in the new file context.

Also registers a load_post handler that settles every loaded tab's agent
state (a file saved mid-turn stores BUSY and an open run; nothing of that
turn runs in this process) and sanitizes persisted chat enums: .blend files
saved by builds with since-removed enum items (e.g. the old ASK chat mode,
stored as int 2) would otherwise spam "current value '2' matches no enum"
bpy.rna warnings on every redraw.
"""

import threading

import bpy
from bpy.app.handlers import persistent

from mixar.config.logging_config import get_logger

from ..constants import SessionState

logger = get_logger(__name__)


def _send_abort_request(session_id: str) -> None:
    """Cancel the backend run through the authenticated agent socket."""
    from mixar.modules.common.agent_rpc.client import request
    try:
        request('cancel', {'session_id': session_id, 'origin': 'file_load'}, mutation=True)
    except Exception as exc:
        logger.warning('Agent cancellation could not be confirmed: %s', exc)


@persistent
def _on_load_pre(*_args) -> None:
    """Abort all running agent sessions before a new file is loaded.

    Iterates all scenes and aborts any that have active sessions.
    """
    import bpy
    from .export_destination import clear_all_destinations
    from .import_source import clear_all_sources
    from .session import get_session_manager
    from .turn_checkpoints import is_restoring

    if is_restoring():
        # A turn-checkpoint restore reads a snapshot of THIS session while it
        # is idle (core/turn_checkpoints.py): the session continues, nothing
        # to abort.
        logger.info("load_pre: turn checkpoint restore in progress, session kept")
        return

    from mixar.modules.common import main_thread_inbox
    main_thread_inbox.clear()
    clear_all_destinations()
    clear_all_sources()

    session = get_session_manager()

    # Collect session IDs from active scenes before cleanup. A scene whose
    # turn is IDLE but whose run is still open has workers building on the
    # backend — that run is aborted too.
    active_session_ids = []
    for scene in bpy.data.scenes:
        state = session.get_state(scene)
        if state in (SessionState.BUSY, SessionState.MODIFYING,
                     SessionState.AWAITING_INPUT) or session.run_open(scene):
            sid = session.get_session_id(scene)
            if sid:
                active_session_ids.append(sid)
            session.set_run(scene, "", False)
            session.set_state(scene, SessionState.IDLE)

    # Inspections can also be queued with no active chat. Never carry a
    # timer or a script admission across replacement of Main.
    from .main_thread_executor import cleanup as flush_executor_queue
    flush_executor_queue()

    if not active_session_ids:
        logger.debug("load_pre: no active agent sessions, no abort needed")
        return

    logger.info(
        f"load_pre: aborting {len(active_session_ids)} active agent session(s)"
    )

    # Stop all agent streams
    from .turn_transport import cleanup_all_turn_handlers
    cleanup_all_turn_handlers()

    # Clean up the agent event queue and timer
    from .queue_processor import cleanup_event_queue
    cleanup_event_queue()

    # Stop loader animations
    from .animation_manager import stop_loader_animation
    stop_loader_animation()

    # End any active agent turn in the executor
    from .executor import get_executor
    get_executor().end_agent_turn()

    # Send abort requests to backend for all active sessions
    for session_id in active_session_ids:
        thread = threading.Thread(
            target=_send_abort_request,
            args=(session_id,),
            daemon=True,
        )
        thread.start()

    logger.info("All agent sessions aborted due to file load")


def settle_loaded_scenes() -> None:
    """Every tab of a freshly read file is idle when connected, offline otherwise.

    The run and turn state are saved with the scene (``SKIP_SAVE`` does
    nothing for a Scene property), so a file saved mid-turn reopens reading
    BUSY with an open run. No turn of that file runs in this process: left
    as is, the pill stays on "Responding…" (no connect event moves it while
    the socket is up) and the reconnect checks treat the dead run as live.
    The saved loader ("Executing workspace script…") stops too. The
    transcript and the saved turn cursor are kept, so the reconnect checks
    and a crash restore's Continue still adopt a turn the server kept
    running. A crash restore reads its file through here too.
    """
    from .jsonrpc_client import get_jsonrpc_client
    from .queue_processor import get_event_processor
    from .session import get_session_manager

    session = get_session_manager()
    processor = get_event_processor()
    client = get_jsonrpc_client()
    online = bool(client is not None and getattr(client, "is_connected", False))
    for scene in bpy.data.scenes:
        try:
            session.set_run(scene, "", False)
            if online:
                session.set_connected(scene)
            else:
                session.set_disconnected(scene)
            processor._clear_loader_bubbles(scene)
        except Exception as e:  # noqa: BLE001 — never break file load
            logger.debug("agent state settle skipped on %r: %s",
                         getattr(scene, "name", "?"), e)


@persistent
def _on_load_post(*_args) -> None:
    """Settle the loaded tabs' agent state and sanitize persisted chat enums.

    mixie_chat_mode is saved in the .blend as an int. Files written by
    builds whose enum had items that no longer exist (the old ASK mode
    stored value 2; the retired LIBRARY mode stored 4; Add-on Project
    deliberately starts at 3) load with an out-of-range int: bpy then logs
    "current value '2' matches no enum" on EVERY read — i.e. every
    footer/bubble redraw — and reads return "". Reset such scenes to
    'AGENT' once, right after load, so the file is clean from then on.

    This is also what lands a .blend saved while Library mode was still
    offered back on 'AGENT' instead of a mode the user can no longer see.

    The island tab (``wm.mixar_bubble_tab``, SKIP_SAVE) then follows the
    loaded scene's mode: an ``ADDON_PROJECT`` file selects the Add-on tab and
    an ``AGENT`` file leaves a stale Add-on tab for Agent, so the strip never
    disagrees with the mode the next send will use (``CHAT_TAB_MODES``).
    """
    import bpy as _bpy

    # load_pre stops the old file's event consumer. The socket can stay live,
    # so resume consumption without requiring another connection or UI send.
    from .turn_events import arm
    arm()

    try:
        settle_loaded_scenes()
    except Exception as e:  # noqa: BLE001 — never break file load
        logger.debug("agent state settle skipped: %s", e)

    for scene in _bpy.data.scenes:
        try:
            if not hasattr(scene, "mixie_chat_mode"):
                continue
            # Invalid persisted ints read back as "" (no matching item).
            if scene.mixie_chat_mode not in (
                'AGENT', 'GENERATE', 'ADDON_PROJECT'
            ):
                scene.mixie_chat_mode = 'AGENT'
                logger.info(
                    "Sanitized stale mixie_chat_mode on scene %r (legacy "
                    "enum value from an older build) -> AGENT", scene.name,
                )
        except Exception as e:  # noqa: BLE001 — never break file load
            logger.debug("chat mode sanitize skipped on %r: %s",
                         getattr(scene, "name", "?"), e)

    _select_tab_for_mode(_bpy.context)


def _select_tab_for_mode(context) -> None:
    """Select the island tab of the active scene's chat mode (see above)."""
    from ...agent_bubble.constants import CHAT_TAB_MODES

    wm = getattr(context, "window_manager", None)
    scene = getattr(context, "scene", None)
    if wm is None or scene is None or not hasattr(wm, "mixar_bubble_tab"):
        return
    mode = getattr(scene, "mixie_chat_mode", "")
    tab = next((t for t, m in CHAT_TAB_MODES.items() if m == mode), None)
    if tab is None or wm.mixar_bubble_tab == tab:
        return
    # Only a chat tab is moved for AGENT; a pane tab stays where the user
    # left it. ADDON_PROJECT always claims its tab, so the chat that sends
    # project_context is the one labelled Add-on.
    if tab == 'ADDON' or wm.mixar_bubble_tab in CHAT_TAB_MODES:
        wm.mixar_bubble_tab = tab


def _sanitize_once():
    """Timer callback: sanitize the file that was open before we registered.

    load_post only covers files opened AFTER registration; the startup
    file (loaded before add-on registration) needs this one-shot pass.
    """
    _on_load_post()
    return None  # don't repeat


def register():
    """Install load handlers (session cleanup, state settle, enum sanitize)."""
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)
    if not bpy.app.timers.is_registered(_sanitize_once):
        bpy.app.timers.register(_sanitize_once, first_interval=0.5)
    from .scene_identity import register as register_scene_identity
    register_scene_identity()
    logger.debug("File load handlers registered")


def unregister():
    """Remove load handlers."""
    from .export_destination import clear_all_destinations
    from .import_source import clear_all_sources

    clear_all_destinations()
    clear_all_sources()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    try:
        if bpy.app.timers.is_registered(_sanitize_once):
            bpy.app.timers.unregister(_sanitize_once)
    except Exception:
        pass
    from .scene_identity import unregister as unregister_scene_identity
    unregister_scene_identity()
    logger.debug("File load handlers unregistered")
