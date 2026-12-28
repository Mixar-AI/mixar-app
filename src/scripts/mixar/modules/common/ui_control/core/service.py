# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded local request pump. Network threads enqueue; Blender stays main-thread."""

from dataclasses import dataclass, field
from pathlib import Path
import queue
import threading
import time
import uuid

import bpy

from ..constants import ACTION_TIMEOUT, MAX_PENDING, UIError
from . import input as native_input, observe, ownership, schema
from .receipt_startup import ReceiptInitializer


@dataclass
class Request:
    owner: str
    name: str
    args: dict
    call_id: str
    session: str
    deadline: float
    done: threading.Event = field(default_factory=threading.Event)
    cancelled: threading.Event = field(default_factory=threading.Event)
    result: dict | None = None
    claimed: bool = False
    document_loaded: bool = False


#: Calls that change the app: claimed once in the durable receipt journal.
MUTATING = {"mixar_ui_act", "mixar_scene_new", "mixar_scene_switch", "mixar_scene_close", "mixar_project_open"}
SCENE_TOOLS = {"mixar_scenes", "mixar_scene_new", "mixar_scene_switch", "mixar_scene_close", "mixar_projects",
               "mixar_project_open"}

_queue = queue.Queue(MAX_PENDING)
_active = None
_registered = False
_receipts = None
_receipt_initializer = ReceiptInitializer()
_requests = {}
_request_lock = threading.Lock()
_disconnected = set()


def _wake():
    """Registration is serialized on main, including arrivals during a final tick."""
    from mixar.modules.common import main_thread_inbox
    main_thread_inbox.post(_arm)


def _arm():
    if _registered and not bpy.app.timers.is_registered(_pump):
        bpy.app.timers.register(_pump, first_interval=0.0, persistent=True)


def submit(owner, name, args, call_id, session=""):
    """Called off the main thread; no bpy access, automatic retries or eval."""
    schema.validate(name, args)
    owner, call_id = str(uuid.UUID(owner)), str(uuid.UUID(call_id))
    if not _registered or _receipts is None:
        raise UIError("not_ready", "Mixar UI controller is starting")
    if name == "mixar_ui_call_status":
        return envelope(_receipts.status(str(uuid.UUID(args["call_id"]))), call_id)
    if name in MUTATING:
        digest = _receipts.digest(session, name, args)
        prior = _receipts.prior(call_id, digest)
        if prior:
            replayed = replay(prior)
            return envelope(replayed, call_id, failed=replayed["status"] != "succeeded",
                            recovery=_recovery(name, replayed))
    timeout = args.get("timeout", ACTION_TIMEOUT) + 2 if name == "mixar_ui_wait" else ACTION_TIMEOUT
    req = Request(owner, name, args, call_id, session, time.monotonic()+timeout)
    with _request_lock:
        if (owner, call_id) in _requests:
            raise UIError("call_pending", "This UI call is already pending; inspect its receipt")
        _requests[owner, call_id] = req
    try:
        _queue.put_nowait(req)
    except queue.Full:
        with _request_lock:
            _requests.pop((owner, call_id), None)
        raise UIError("ui_busy", "UI request queue is full; no action accepted") from None
    _wake()
    if not req.done.wait(timeout+1):
        req.cancelled.set()
        if name in MUTATING:
            return envelope({"error_type": "outcome_unknown", "error": "UI response timed out; inspect the "
                             "current UI and this call's mixar_ui_call_status before further action"},
                            call_id, failed=True, recovery="outcome_unknown")
        return envelope({"error_type": "outcome_unknown",
                         "error": "UI response timed out; inspect the current UI before further action"},
                        call_id, failed=True)
    return req.result


def cancel(owner, call_id=None):
    """Thread-safe cancellation, including requests not yet admitted."""
    with _request_lock:
        if call_id is None and len(_disconnected) < MAX_PENDING:
            _disconnected.add(owner)
        for (principal, identity), req in _requests.items():
            if principal == owner and (call_id is None or identity == call_id):
                req.cancelled.set()
    _wake()


def envelope(result, call_id, *, failed=False, blocks=(), recovery=None):
    """The model reads ``content`` and ``structuredContent``: the result and, only
    when ``recovery`` names an open receipt status, ``usage: {call_id, status}``
    for mixar_ui_call_status. Local tools move no credits, so they otherwise show
    no usage block (the backend's response-minimization rule); the full receipt
    rides in ``_meta`` alone."""
    import json
    usage = {"call_id": call_id, "status": recovery or ("failed" if failed else "succeeded"),
             "surface": "local_ui", "invocation_credits": 0, "credits_charged": 0,
             "generation_credits": None, "generation_billing": "existing_job_queue"}
    payload = {"result": result}
    if recovery:
        payload["usage"] = {"call_id": call_id, "status": recovery}
    return {"content": [{"type": "text", "text": json.dumps(payload)}, *blocks],
            "structuredContent": payload, "isError": failed,
            "_meta": {"mixar/request-id": call_id, "mixar/usage": usage}}


def replay(prior):
    """A recovered mutation: its recorded status, never a second execution."""
    return {"replayed": True, "status": prior["status"]}


def _recovery(name, result, *, failed=False, claimed=False):
    """The receipt status the model needs for mixar_ui_call_status, or None: only a
    claimed mutation that did not succeed, or a replay whose outcome is open."""
    if name not in MUTATING:
        return None
    if isinstance(result, dict) and result.get("replayed"):
        return None if result.get("status") == "succeeded" else result.get("status") or "outcome_unknown"
    return "outcome_unknown" if failed and claimed else None


def _signed_in():
    from mixar.modules.mcp_bridge.core import runtime
    if not runtime.enabled():
        raise UIError("mcp_disabled", "Mixar MCP is disabled")
    wm = bpy.context.window_manager
    if (not getattr(wm, "mixie_chat_is_logged_in", False)
            or getattr(wm, "mixie_chat_session_expired", False)):
        from mixar.modules.space_mixie_chat.ui.operators import auth_ops
        if getattr(auth_ops, "_auth_check_started", False):
            # Every file load re-checks the stored sign-in in the background.
            raise UIError("not_ready", "Mixar is restoring your sign-in after opening a file; try again in a few seconds")
        raise UIError("signin_required", "Sign in to Mixar before controlling its UI")


def _is_signed_in():
    wm = bpy.context.window_manager
    return bool(getattr(wm, "mixie_chat_is_logged_in", False)) and not getattr(wm, "mixie_chat_session_expired", False)


def _server_connected():
    try:
        from mixar.modules.space_mixie_chat.core.connection_manager import get_connection_manager
        return bool(get_connection_manager().is_connected)
    except Exception:  # noqa: BLE001 - status only
        return False


def _eligible():
    from mixar.modules.mcp_bridge.core import eligibility
    _signed_in()
    state = eligibility.status()
    if not state["eligible"]:
        messages = {"backend_update_required": "This backend needs the Mixar UI-control update",
                    "desktop_not_connected": "Mixar is not connected to its server yet; wait for it to reconnect",
                    "client_update_required": "Update Mixar to use UI control",
                    "account_unavailable": "This Mixar account cannot use UI control"}
        raise UIError(state["reason"], messages.get(state["reason"], "Wait for Mixar sign-in and UI eligibility renewal"))


def _scene_tool(req):
    """Scene tabs and projects: changed like the scene tab rail and File menu (no native input)."""
    from mixar.modules.mcp_bridge.core import projects, scene_tabs
    _signed_in()
    if req.name == "mixar_scenes":
        return scene_tabs.list_scenes()
    if req.name == "mixar_projects":
        return projects.list_projects()
    digest = _receipts.digest(req.session, req.name, req.args)
    prior = _receipts.prior(req.call_id, digest)
    if prior:
        return replay(prior)
    if req.name == "mixar_project_open":
        path = projects.preflight(req.args)
    else:
        scene_tabs.preflight(req.name, req.args)
    _receipts.claim(req.call_id, digest)
    req.claimed = True
    if req.name == "mixar_project_open":
        result = projects.open_project(path, req.args.get("unsaved", "refuse"))
    elif req.name == "mixar_scene_new":
        result = scene_tabs.new_scene(req.args.get("name", ""))
    elif req.name == "mixar_scene_close":
        result = scene_tabs.close_scene(req.args["session"], req.args.get("contents", "refuse"))
    else:
        result = scene_tabs.switch_scene(req.args["session"])
    observe.invalidate()  # Observations belong to the scene that was shown.
    return result


UI_CONTROL_OFF = ("Interface control is off, so Mixar's interface cannot be inspected or clicked. To use it, ask "
                  "the user to turn on 'Let AI apps control Mixar's interface' in the profile menu > Connect MCP. "
                  "Scene work uses the scene tools; mixar_ui_context reports whether they are available")


def _run(req):
    from mixar.modules.mcp_bridge.core import eligibility, runtime
    if req.name in SCENE_TOOLS:
        return _scene_tool(req), []
    if req.name in schema.UI_INPUT and not runtime.ui_control_enabled():
        raise UIError("ui_control_off", UI_CONTROL_OFF)
    win = observe.main_window()
    if req.session and win.scene.mixie_session_id != req.session:
        from mixar.modules.mcp_bridge.core.lease import DOCUMENT_CHANGED
        if not any(getattr(scene, "mixie_session_id", "") == req.session for scene in bpy.data.scenes):
            raise UIError("document_changed", DOCUMENT_CHANGED)
        raise UIError("context_changed", "The selected scene is no longer active; inspect the current context")
    if req.name == "mixar_ui_context":
        if req.args.get("release"):
            ownership.release(req.owner, require_settled=True)
        return {"contract": "mixar_ui_v1", "session_id": win.scene.mixie_session_id,
                "scene_name": win.scene.name, "eligible": eligibility.valid(),
                "account_status": eligibility.status(),
                "input_busy": ownership.active(), "event_simulate": bpy.app.use_event_simulate,
                "ui_control": runtime.ui_control_enabled(), "signed_in": _is_signed_in(),
                "server_connected": _server_connected()}, []
    if req.name == "mixar_ui_observe":
        settle_deadline = min(req.deadline, time.monotonic()+2)
        while ownership.settling():
            if time.monotonic() >= settle_deadline:
                raise UIError("ui_busy", "The scene finished but its viewport is still unlocking")
            yield 0.025
        if req.args.get("image"):
            # Let cached window buffers catch up before returning pixels. Merely
            # tagging one redraw can still expose the previous frame on Metal.
            for _ in range(3):
                for window in bpy.context.window_manager.windows:
                    for area in window.screen.areas:
                        area.tag_redraw()
                yield 0.05
        return (yield from observe.settled(observe.observe, req.owner, req.args))
    if req.name == "mixar_ui_act":
        _eligible()
        digest = _receipts.digest(req.session, req.name, req.args)
        prior = _receipts.prior(req.call_id, digest)
        if prior:
            return replay(prior), []
        yield from observe.settled(observe.resolve, req.owner, req.args["context"], req.args["target"])
        ownership.prepare(req.owner)
        _receipts.claim(req.call_id, digest)
        req.claimed = True
        return (yield from native_input.run(req.owner, req.args)), []
    if req.name == "mixar_ui_wait":
        end = time.monotonic()+req.args.get("timeout", 10)
        while True:
            try:
                found = any(observe.matches(w, req.args["query"]) for w in observe.widgets())
            except observe.Pending:
                found = None  # Mid-redraw: neither present nor absent yet.
            if found is not None and found == req.args.get("present", True):
                return {"condition_met": True}, []
            if time.monotonic() >= end:
                return {"condition_met": False}, []
            yield 0.05


def _finish(req, result, *, failed=False, status="succeeded", blocks=()):
    if req.name == "mixar_ui_act":
        if req.claimed:
            # Even geometry edits that leave the view matrix unchanged consume
            # their observation. Receipt replay is resolved before target lookup.
            observe.invalidate()
        if failed:
            ownership.release(req.owner)
    if req.name in MUTATING:
        try:
            if req.claimed:
                _receipts.finish(req.call_id, status)
        except Exception:
            failed = True
            result = {**result, "error_type": "outcome_unknown", "receipt_status": "outcome_unknown"}
    req.result = envelope(result, req.call_id, failed=failed, blocks=blocks,
                          recovery=_recovery(req.name, result, failed=failed, claimed=req.claimed))
    req.done.set()
    with _request_lock:
        _requests.pop((req.owner, req.call_id), None)


def _pump():
    global _active
    if not _registered:
        return None
    with _request_lock:
        disconnected = list(_disconnected)
        _disconnected.clear()
    for owner in disconnected:
        ownership.release(owner)
    leased = ownership.active()  # Also expires an idle native lease and releases held input.
    if _active is None:
        try:
            req = _queue.get_nowait()
        except queue.Empty:
            from mixar.modules.common import main_thread_inbox
            return 0.05 if leased or not main_thread_inbox.installed() else None
        _active = (req, _run(req))
    req, gen = _active
    try:
        if req.cancelled.is_set() and req.document_loaded and req.name == "mixar_ui_act":
            # The input itself opened or created a document (File > New, a recent
            # file): it was delivered and its effect is known.
            _finish(req, {"input_delivered": True, "document_loaded": True,
                          "note": "This action loaded a document. Bind its scene with mixar_ui_context(session="
                                  "<session_id>) before further work."})
            return 0.02
        if req.cancelled.is_set() or time.monotonic() >= req.deadline:
            raise UIError("outcome_unknown", "Action interrupted; partial effects may remain")
        if req.name == "mixar_ui_act":
            _eligible()
        delay = next(gen)
        return min(0.1, max(0.02, float(delay or 0.02)))
    except StopIteration as done:
        result, blocks = done.value
        _finish(req, result, blocks=blocks)
    except UIError as exc:
        _finish(req, exc.result(), failed=True,
                status="outcome_unknown" if req.claimed else "failed")
    except Exception:
        _finish(req, {"error_type": "outcome_unknown", "error": "UI operation could not complete; inspect the current UI"},
                failed=True, status="outcome_unknown")
    finally:
        if req.done.is_set():
            gen.close()
            _active = None
    return 0.02


@bpy.app.handlers.persistent
def before_load(*_args):
    if _active:
        _active[0].document_loaded = True
    invalidate()


@bpy.app.handlers.persistent
def after_load(*_args):
    observe.invalidate()
    ownership.reset_after_load()
    _arm()  # load_pre may have discarded an outstanding wake


@bpy.app.handlers.persistent
def invalidate(*_args):
    observe.invalidate()
    ownership.release()
    if _active:
        _active[0].cancelled.set()
    # Existing observations can never resolve in the replacement document.


def register():
    """Finish registration when durable receipts are ready; never wait on disk."""
    global _registered, _receipts
    if _registered:
        return True
    if not hasattr(bpy.context.window_manager, "mixar_ui_enable"):
        return False
    if _receipts is None:
        path = Path(bpy.utils.user_resource('CONFIG')) / "mixar" / "ui-control" / "receipts.sqlite"
        _receipts = _receipt_initializer.poll(path)
    if _receipts is None:
        return False
    for name in ("undo_pre", "redo_pre"):
        handlers = getattr(bpy.app.handlers, name)
        if invalidate not in handlers:
            handlers.append(invalidate)
    if before_load not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(before_load)
    if after_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(after_load)
    bpy.app.timers.register(_pump, first_interval=0.1, persistent=True)
    _registered = True
    return True


def receipt_startup_status():
    return _receipt_initializer.status()


def unregister(shutdown=False):
    global _registered, _receipts
    _registered = False
    _receipt_initializer.cancel()
    if not shutdown and _receipts is not None:
        invalidate()
        bpy.context.window_manager.mixar_ui_enable(enabled=False)
        for name in ("undo_pre", "redo_pre"):
            handlers = getattr(bpy.app.handlers, name)
            if invalidate in handlers:
                handlers.remove(invalidate)
        if before_load in bpy.app.handlers.load_pre:
            bpy.app.handlers.load_pre.remove(before_load)
        if invalidate in bpy.app.handlers.load_pre:  # Registered there by older builds.
            bpy.app.handlers.load_pre.remove(invalidate)
        if after_load in bpy.app.handlers.load_post:
            bpy.app.handlers.load_post.remove(after_load)
        if bpy.app.timers.is_registered(_pump):
            bpy.app.timers.unregister(_pump)
    else:
        ownership.forget()
    if _receipts:
        _receipts.close()
        _receipts = None
