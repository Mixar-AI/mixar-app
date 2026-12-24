# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""One ready script per GUI pass, with round-robin lanes and deferred replies."""
from collections.abc import Callable
from mixar.config.logging_config import get_logger
import threading
import time
from types import BuiltinFunctionType
from typing import Optional

import bpy

from mixar.modules.common.agent_execution import pump
from mixar.modules.common.agent_execution.diagnostics import DispatchClock, record_phase
from mixar.modules.common.agent_execution.request import ExecutionEnvelope, ExecutionRequest

from .executor import get_executor
from .main_thread_routing import (
    archive_history, restore_after, route_request, _request_session_id, _note_output_landed,
    _request_save_point,
)
from . import created_scene_notice
from . import script_lanes as lanes
from .script_prefetch import maybe_start_prefetch
from ..constants import TIMER_INTERVAL

logger = get_logger(__name__)

_resolve_agent_context_ids = pump.resolve_agent_context_ids

# Fence enqueue against reset while prefetch starts on the socket thread.
_generation = 0
_timer_lock = threading.Lock()
# All reads and writes of _timer_active take _timer_lock. A producer racing
# the idle check can otherwise strand an RPC until the agent times out.
_timer_active = False
_timer_fn = None  # the closure currently registered with bpy.app.timers
_shutdown_requested = False

_execution_gate_until: float = 0.0

# Refuse immediately during native renders. Holding the queue until render
# completion stalled entire turns (docs/render-job-contract.md).
# A long native call can release the GIL while the UI is still occupied.
# The socket liveness probe reads this marker then to distinguish work from
# a freeze without waiting for the main thread or touching scene data.
_inflight_lock = threading.Lock()
_inflight: Optional[dict] = None
_deferrable_depth = 0
_deferrable_tool = ""
_deferred_claimed = False
# Only templates returning one job key unmodified can defer. A script
# inspecting or discarding the result could otherwise orphan a worker.
DEFERRED_JOB_TOOLS = frozenset({"export_asset"})


def _set_inflight(tool_name: str, request_id: str, session_id: str) -> None:
    global _inflight
    with _inflight_lock:
        _inflight = {
            "tool_name": tool_name,
            "request_id": request_id,
            "session_id": session_id,
            "_started": time.monotonic(),
        }


def _clear_inflight() -> None:
    global _inflight
    with _inflight_lock:
        _inflight = None


def get_inflight_script() -> Optional[dict]:
    """Thread-safe liveness marker, including held-open previews."""
    with _inflight_lock:
        info = dict(_inflight) if _inflight else None
    if info is None:
        from .preview_deferral import get_pending_inflight
        return get_pending_inflight()
    info["elapsed_s"] = round(time.monotonic() - info.pop("_started"), 1)
    return info


def _send_error_response(request_id: str, error: str, error_type: str = "", req=None) -> None:
    """Reply to a script request with a failure result (mirrors the stale-session
    path). No-op for notifications or when no client is connected."""
    from .jsonrpc_client import get_jsonrpc_client
    result = {"success": False, "error": error}
    if error_type:
        result["error_type"] = error_type
    pump.respond(get_jsonrpc_client(), req or ExecutionRequest(request_id, ""), result)


def queue_script_request(
    script: str,
    request_id: str,
    tool_name: str = "unknown",
    session_id: str = "",
    agent_ctx: Optional[dict] = None,
    envelope: Optional[dict] = None,
) -> None:
    """Receive on the socket and start prefetch before GUI admission."""
    global _execution_gate_until
    generation = _generation
    if _shutdown_requested:
        _send_error_response(request_id, "Executor is shutting down", "executor_shutdown")
        return

    # Start texture downloads on receipt so the UI never waits on network I/O.
    req = ExecutionRequest(
        request_id=request_id,
        script=script,
        tool_name=tool_name,
        session_id=session_id,
        agent_ctx=agent_ctx,
        envelope=ExecutionEnvelope.parse(envelope),
    )
    record_phase(req, "received")
    try:
        req.prefetch = maybe_start_prefetch(script, tool_name)
    except Exception:
        logger.exception("Asset prefetch setup failed (id: %s)", request_id)
        _send_error_response(request_id, "Asset prefetch setup failed; nothing was executed",
                             "prefetch_failed", req)
        return
    with _timer_lock:
        stale = _shutdown_requested or generation != _generation
        accepted = not stale and lanes.enqueue(req)
        if accepted:
            # Let the finalized planning text draw before synchronous execution.
            _execution_gate_until = max(_execution_gate_until, time.monotonic() + 0.05)
    if stale:
        _send_error_response(request_id, "Executor reset; nothing was executed", "executor_reset", req)
        return
    if not accepted:
        logger.warning(f"Request queue full, dropping {tool_name} (id: {request_id})")
        _send_error_response(request_id, "Script queue is full; nothing was executed", "queue_full", req)
        record_phase(req, "queue_rejected")
        return
    record_phase(req, "queued")
    _ensure_timer_running()


def has_pending_requests() -> bool:
    return lanes.pending()


def gate_execution(delay: float = 0.05) -> None:
    """Let the planning text draw before executing a script."""
    global _execution_gate_until
    _execution_gate_until = max(_execution_gate_until, time.monotonic() + delay)


def _ensure_timer_running() -> None:
    """Fresh timer identity per wake. Socket producers never register bpy timers."""
    # Blender keys registrations by identity. Reusing a retiring callback
    # during its final return can silently drop the next registration.
    global _timer_active, _timer_fn
    if _shutdown_requested:
        return

    if threading.current_thread() is not threading.main_thread():
        from mixar.modules.common import main_thread_inbox
        # Without GUI bootstrap the headless LaneQueue drains these directly.
        with _timer_lock:
            if not _timer_active:
                main_thread_inbox.post(_ensure_timer_running)
        return

    with _timer_lock:
        if _timer_active or not lanes.pending():
            return

        def _tick():
            if _timer_fn is not _tick or _shutdown_requested:
                return None
            try:
                return _process_one_request()
            except Exception:
                # Blender unregisters a timer whose callback raises. Keep the
                # flag and callback alive together so later requests can run.
                logger.exception("Executor timer tick failed")
                return _stop_timer_if_idle()

        try:
            bpy.app.timers.register(_tick, first_interval=0.01)
            _timer_fn = _tick
            _timer_active = True
        except Exception as e:
            _timer_active = False
            logger.error(f"Failed to start timer: {e}")
            dropped = lanes.drain(lambda _req: True)
        else:
            return
    for req in dropped:
        _send_error_response(req.request_id, "Executor timer unavailable; nothing was executed",
                             "executor_unavailable", req)


def _stop_timer_if_idle() -> Optional[float]:
    """A producer must see the cleared flag or this check must see its work."""
    global _timer_active
    with _timer_lock:
        if lanes.pending():
            return TIMER_INTERVAL
        _timer_active = False
        return None


def _reject_stale_session(req: ExecutionRequest) -> None:
    """Drop a script queued for a session that is no longer active."""
    logger.warning(
        "Dropping stale script %s (id: %s) — no active agent session",
        req.tool_name, req.request_id,
    )
    _send_error_response(req.request_id, "Agent session not active", req=req)
    # The dropped script may have been the backend's remove_scene cleanup
    # for an agentlane:* workspace — sweep leaked lane scenes ourselves.
    try:
        from .lane_scene_sweep import schedule_lane_scene_sweep
        schedule_lane_scene_sweep(parent_session_id=_request_session_id(req))
    except Exception:
        logger.debug("lane scene sweep scheduling skipped", exc_info=True)


_last_pass = None


def _process_one_request() -> Optional[float]:
    """Run one queued script on main; yield to the UI between requests."""
    if not lanes.pending():
        stop = _stop_timer_if_idle()
        if stop is None:
            return None  # No more requests, stop timer

    global _last_pass
    from mixar.modules.common.main_thread_inbox import iteration
    current = iteration()
    if current is not None and current == _last_pass:
        return TIMER_INTERVAL

    from .queue_processor import drain_pending_events
    try:
        drain_pending_events()
    except Exception:
        logger.exception("Agent event drain failed; continuing the script queue")

    if time.monotonic() < _execution_gate_until:
        return TIMER_INTERVAL

    req, status, lane = lanes.take_next()
    if status == pump.EMPTY:
        return _stop_timer_if_idle()
    if status == pump.HOLDING:
        return TIMER_INTERVAL
    _last_pass = current
    try:
        # Scope the macOS activity to ready work. Idle timers, network waits and
        # deferred renders must never keep the process active.
        activity = getattr(getattr(bpy, "app", None), "_mixar_agent_activity", None)
        if isinstance(activity, BuiltinFunctionType):
            return activity(lambda: _execute_dequeued_request(req, status, lane))
        return _execute_dequeued_request(req, status, lane)
    except Exception:
        logger.exception("Failed to dispatch request %s", req.request_id)
        if req.response_deferred or req.response_attempted:
            return _stop_timer_if_idle()
        from .jsonrpc_client import get_jsonrpc_client
        pump.respond(get_jsonrpc_client(), req, {"success": False,
                     "error": "Executor dispatch failed; inspect state before retrying",
                     "error_type": "executor_dispatch_failed", "effects_uncertain": True})
        return _stop_timer_if_idle()


def _execute_dequeued_request(req, status, lane) -> Optional[float]:
    """Dispatch a taken request; execution failures never strand the next one."""
    global _deferrable_depth, _deferrable_tool, _deferred_claimed
    dispatch = DispatchClock(req)
    previous = lanes.switch_to(lane)
    if previous is not None:
        from mixar.modules.common.scenes_log import slog
        slog("queue.switch", None, session_id=lane, previous=previous[:8],
             tool=req.tool_name)
    if status in (pump.PREFETCH_FAILED, pump.PREFETCH_EXPIRED):
        refusal = pump.prefetch_refusal(req, status)
        logger.warning("Refusing %s (id: %s): %s", req.tool_name, req.request_id, refusal["error"])
        _send_error_response(req.request_id, refusal["error"], refusal.get("error_type", ""), req)
        return _stop_timer_if_idle()

    from mixar.modules.mcp_bridge.core.lease import authorize_script, is_inspection, script_scope
    refusal = authorize_script(req.session_id, req.agent_ctx)
    if refusal is not None:
        _send_error_response(req.request_id, refusal["error"], refusal["error_type"])
        return _stop_timer_if_idle()
    inspection = is_inspection(req.session_id, req.agent_ctx)
    scope = script_scope(req.session_id, req.agent_ctx)  # Its blocked job features.

    from .session import get_session_manager
    chat_session_id = _request_session_id(req)
    if not inspection and not get_session_manager().has_active_session(chat_session_id):
        _reject_stale_session(req)
        return _stop_timer_if_idle()

    from .render_gate import refuse_during_render
    if refuse_during_render(req):
        return _stop_timer_if_idle()

    from .steps_recorder import record_step_start, record_step_end

    logger.info(f"Executing {req.tool_name} (id: {req.request_id})")
    _set_inflight(req.tool_name, req.request_id, req.session_id)

    target_scene = chat_scene = None
    scenes_before = None
    did_switch = execution_started = False
    result_dict = None
    try:
        dispatch.mark("admission_ms")
        target_scene, did_switch, route_error = route_request(
            req.session_id, req.tool_name, req.request_id
        )
        dispatch.mark("route_ms")
        if route_error is not None:
            result_dict = {"success": False, "error": route_error, "error_type": "route_failed"}
        else:
            chat_scene = target_scene if target_scene else getattr(bpy.context, "scene", None)
            if chat_scene and not inspection:
                record_step_start(chat_scene, req.request_id, req.tool_name, req.script,
                                  call_id=str((req.agent_ctx or {}).get("call_id") or ""))
            executor = get_executor()
            if executor._execution_lock.locked():
                result_dict = {"success": False, "error": "Previous script still executing"}
            else:
                execution_started = True
                _deferrable_depth += 1
                _deferrable_tool, _deferred_claimed = req.tool_name, False
                try:
                    with scope:
                        if target_scene is not None and not inspection:
                            scenes_before = created_scene_notice.snapshot(chat_session_id, req.agent_ctx)
                        dispatch.mark("prepare_ms")
                        if inspection:
                            result_dict = pump.execute_request(req, executor, inspection=True)
                        else:
                            result_dict = pump.execute_request(req, executor, on_success=_note_output_landed)
                finally:
                    _deferrable_depth -= 1
                    _deferrable_tool, _deferred_claimed = "", False
    except Exception:
        logger.exception("Executor request failed (id: %s)", req.request_id)
        result_dict = {"success": False, "error": "Executor request failed",
                       "error_type": "executor_failed", "effects_uncertain": execution_started}
    finally:
        try:
            restore_after(did_switch)
        except Exception:
            logger.exception("Executor scene restore failed (id: %s)", req.request_id)
        _clear_inflight()
        created_scene_notice.announce_created_scenes(scenes_before)

    from .preview_deferral import defer_response, deferred_preview_key
    deferred_key = deferred_preview_key(result_dict)
    if deferred_key is None:
        held = _defer_worker_job(req, result_dict, chat_scene)
    else:
        held = defer_response(req, deferred_key, scene=chat_scene, initial_result=result_dict)
    if not held:
        try:
            if not inspection:
                archive_history(req.tool_name, req.script, result_dict, chat_scene, req.request_id)
                if chat_scene:
                    record_step_end(chat_scene, req.request_id, result_dict, req.session_id)
        except Exception:
            logger.exception("Executor history failed (id: %s)", req.request_id)
        from .jsonrpc_client import get_jsonrpc_client
        # Reply directly via the socket outbound queue. Cross-thread response
        # polling caused embedded Python segfaults.
        pump.respond(get_jsonrpc_client(), req, result_dict)

    if execution_started:
        from mixar.modules.common.render_worker import keep_warm
        keep_warm.note_agent_activity()

    if not inspection:
        _request_save_point("agent_script")

    # Back-to-back edit-mode operations need a breather for mesh teardown
    # and evaluation. Another tab can use the next pass immediately.
    if lanes.pending():
        return TIMER_INTERVAL if lanes.other_pending(lane) else 0.50

    return _stop_timer_if_idle()  # Stop timer when queue empty


def _defer_worker_job(req, result_dict, chat_scene) -> bool:
    """Hold the reply of a script that handed its work to a background worker
    (``{"__deferred_job__": key}``); the job's owner answers it."""
    from .preview_deferral import deferred_job_key, defer_job
    key = deferred_job_key(result_dict)
    if key is None:
        return False
    from . import export_package
    return defer_job(req, key, poll=export_package.poll_job, cancel=export_package.cancel_job,
                     max_s=export_package.WORKER_REPLY_MAX_S, scene=chat_scene,
                     initial_result=result_dict)


def accepts_deferred_jobs() -> bool:
    return _deferrable_depth > 0


def may_defer_job() -> bool:
    return accepts_deferred_jobs() and _deferrable_tool in DEFERRED_JOB_TOOLS \
        and not _deferred_claimed


def claim_deferred_job() -> bool:
    """Take the script's one deferral (the call is about to return its key)."""
    global _deferred_claimed
    if not may_defer_job():
        return False
    _deferred_claimed = True
    return True


def run_on_main_thread(fn: Callable[[], None]) -> bool:
    """Schedule once on main; return False on shutdown or registration failure."""
    if _shutdown_requested:
        logger.debug("Dropping main-thread callback during shutdown")
        return False

    from mixar.modules.common.main_thread_inbox import schedule
    return schedule(fn)


def resume() -> None:
    """Re-arm after unregister/reload; module state survives re-registration."""
    global _shutdown_requested
    _shutdown_requested = False


def flush_session(session_id: str) -> int:
    """Abort only the named chat and its lanes, answering every dropped RPC."""
    def _mine(req) -> bool:
        return lanes.lane_key(req) == session_id or _request_session_id(req) == session_id

    dropped = lanes.drain(_mine)
    from .preview_deferral import fail_pending
    fail_pending("executor_reset", session_id=session_id)
    for req in dropped:
        try:
            _send_error_response(req.request_id, "Agent session not active", req=req)
        except Exception:  # noqa: BLE001
            pass
    if dropped:
        logger.info("Flushed %d queued script(s) of session %s", len(dropped), session_id[:8])
    return len(dropped)


def cleanup(shutdown: bool = False, session_id: Optional[str] = None) -> None:
    """Only None resets all tabs. Never inspect RNA at shutdown."""
    global _timer_active, _timer_fn, _execution_gate_until, _shutdown_requested

    if session_id is not None:
        if session_id:
            flush_session(session_id)
        return

    global _generation, _last_pass
    with _timer_lock:
        _generation += 1
        if shutdown:
            _shutdown_requested = True
        dropped = lanes.drain(lambda _req: True)
        lanes.clear()
        _last_pass = None
        _execution_gate_until = 0.0
        timer_fn = _timer_fn
        _timer_fn = None
        _timer_active = False

    try:
        if timer_fn is not None and bpy.app.timers.is_registered(timer_fn):
            bpy.app.timers.unregister(timer_fn)
    except Exception:
        pass

    try:
        from .preview_deferral import fail_pending
        fail_pending("executor_reset", update_scene=not shutdown)
    except Exception:
        logger.debug("preview deferral flush skipped", exc_info=True)

    for req in dropped:
        _send_error_response(req.request_id, "Executor reset; nothing was executed", "executor_reset", req)
