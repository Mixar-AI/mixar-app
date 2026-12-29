# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""One deferred fresh turn. Keep only values, never RNA, across timer ticks."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import time
import uuid

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import rpt_

logger = get_logger(__name__)
_waiting = None
_GRACE = 1.5
_OPTIONS = ("mixie_chat_mode", "mixie_chat_auto_mode", "mixie_chat_plan_enabled")
_MEDIA = ("image_path", "image_source", "display_name", "imported_object_names",
          "scribble_view", "is_moodboard")


def waiting():
    return _waiting is not None


def _notice(title, body):
    try:
        from mixar.modules.common.notifications import get_notification_store
        get_notification_store().push("warning", title, body=body)
    except Exception:
        logger.exception("Could not display Send status")


def warn():
    # Already dispatched, with no capture or a failed publication.
    logger.warning("Turn checkpoint unavailable. This turn cannot be reverted.")
    _notice(rpt_("Checkpoints"), rpt_("No checkpoint was saved for this turn. "
                                      "You won’t be able to revert it."))


def _failed():
    logger.warning("Could not deliver queued Send")
    _notice(rpt_("Message not sent"), rpt_("Failed to send message"))


def _values(source, keys):
    return {k: getattr(source, k) for k in keys if hasattr(source, k)}


def _append(collection, rows):
    for fields in rows:
        row = collection.add()
        for key, value in fields.items():
            setattr(row, key, value)


def _scene(item):
    import bpy
    return next((s for s in bpy.data.scenes if s.session_uid == item["scene"]), None)


def _remove(scene, item):
    if scene is not None:
        for i, msg in enumerate(scene.mixie_chat_messages):
            if getattr(msg, "bubble_id", "") == item["id"]:
                scene.mixie_chat_messages.remove(i)
                break


def _bubble(scene, item):
    msg = scene.mixie_chat_messages.add()
    msg.bubble_id = item["id"]
    msg.sender, msg.text = 'USER', item["text"]
    if item.get("history"):
        _append(msg.attachments, item["history"])
    return msg


@contextmanager
def _best_effort(action):
    try:
        yield
    except Exception:
        logger.exception("Could not %s", action)


def _stop_timer():
    import bpy
    with _best_effort("unregister Send timer"):
        if bpy.app.timers.is_registered(_retry):
            bpy.app.timers.unregister(_retry)


def _clear():
    import bpy
    global _waiting
    _waiting = None
    with _best_effort("release snapshot hold"):
        bpy.context.window_manager.mixar_snapshot_waiting(False)
    for name in ("load_pre", "exit_pre"):
        with _best_effort("remove Send handler"):
            handlers = getattr(bpy.app.handlers, name)
            if cancel in handlers:
                handlers.remove(cancel)
    with _best_effort("redraw chat"):
        from .ui_utils import redraw_chat_areas
        redraw_chat_areas()


def _return_draft(scene, item):
    import bpy
    _failed()
    if item["override"] and not item["preserve"]:
        wm = bpy.context.window_manager
        if hasattr(wm, "mixie_chat_quick_prompt_input") and not wm.mixie_chat_quick_prompt_input:
            wm.mixie_chat_quick_prompt_input = item["override"]
    if scene is None or scene.mixie_session_id != item["session"] or "payload" not in item:
        return
    if not item["override"]:
        if scene.mixie_chat_input:
            # Never concatenate into a bounded, actively edited draft. Keep
            # the unsent text visible without counting it as a user turn.
            from .message_helpers import add_agent_message
            notice = rpt_("Message not sent") + "\n" + item["text"]
            for start in range(0, len(notice), 4096):
                add_agent_message(scene, notice[start:start + 4096], local_notice=True)
        else:
            scene.mixie_chat_input = item["text"]
    _append(scene.mixie_chat_pending_attachments, item["media"])
    if item.get("feedback"):
        from mixar.modules.scribble_mark.core import feedback
        feedback.restore(scene, item["feedback"])


def cancel(*_args):
    if not _waiting:
        return
    _stop_timer()
    item = _waiting
    try:
        scene = _scene(item)
        _remove(scene, item)
        _return_draft(scene, item)
    finally:
        _clear()


@contextmanager
def _options(scene, item):
    # composer_send reads the active mode, plan and auto switch synchronously.
    # Only its video preflight consults the *next* draft. Isolate that case
    # after capture, without touching normal drafts or sending new media.
    from .attachment_validation import pending_video_attachments
    previous = _values(scene, item["options"])
    media = scene.mixie_chat_pending_attachments
    hidden = [_values(a, _MEDIA) for a in media] if pending_video_attachments(scene) else []
    try:
        if hidden:
            media.clear()
        for key, value in item["options"].items():
            if value != previous[key]:
                setattr(scene, key, value)
        yield
    finally:
        for key, value in previous.items():
            if value != item["options"][key]:
                setattr(scene, key, value)
        _append(media, hidden)


def refused(scene, record):
    """Leave the receipt unpublished and undo a provisional session assignment."""
    if (record and "_unsent" in record and record["session_was_new"]
            and scene is not None and scene.mixie_session_id == record["session_id"]):
        scene.mixie_session_id = ""
        if hasattr(scene, "mixie_checkpoint_session_id"):
            scene.mixie_checkpoint_session_id = record["_unsent"]


def bind(scene, record, user_msg):
    """Called only after dispatch. Missing checkpoints never veto a turn."""
    if not record:
        warn()
        return
    if record.pop("_unsent", None) is not None:
        with _best_effort("schedule checkpoint cleanup"):
            from mixar.modules.session_recovery import snapshots
            from .turn_checkpoints import _queue_prune
            _queue_prune(record["session_id"], snapshots)
    with _best_effort("bind turn checkpoint"):
        from . import turn_checkpoints
        from .turn_transport import get_turn_handler
        handler = get_turn_handler(scene.name)
        request_id = getattr(handler, "last_command_id", "") or getattr(user_msg, "bubble_id", "")
        turn_checkpoints.bind_request(record, request_id)


def _held_message(scene, item):
    return next((m for m in scene.mixie_chat_messages if getattr(m, "bubble_id", "") == item["id"]), None)


def placeholder(scene, item=None):
    """Reacquire the last user bubble after removing stale loaders and adding one.

    Either operation can reallocate the collection. Starting the loader's
    animation timer can also fail after insertion.
    """
    from .message_helpers import add_turn_placeholder
    with _best_effort("show turn placeholder"):
        add_turn_placeholder(scene)
    if item is not None:
        return _held_message(scene, item)
    messages = scene.mixie_chat_messages
    return messages[-1] if getattr(messages[-1], "sender", "") == "USER" else messages[-2]


def _deliver(scene, item, record):
    from .composer_send import send_user_message
    with _options(scene, item):
        # A failed readiness check can leave the transient bubble in place.
        with _best_effort("restore Send bubble"):
            if _held_message(scene, item) is None:
                _bubble(scene, item)
        msg = placeholder(scene, item)
        payload = item["payload"]
        payload.user_message = msg
        try:
            ok, error = send_user_message(scene, payload)
            if not ok:
                raise RuntimeError(error)
        except Exception:
            # start_session may have just named a new conversation.
            if not item["session"]:
                item["session"] = scene.mixie_session_id
            from .queue_processor import get_event_processor
            get_event_processor()._clear_loader_bubbles(scene)
            raise
        finally:
            payload.user_message = None
        item["sent"] = True
        bind(scene, record, msg)


def _attempt(scene, item, due):
    """Return (receipt, retry delay). Only a transient refusal buys time."""
    import bpy
    from . import turn_checkpoints as cp
    with _best_effort("capture queued turn"):
        wm = bpy.context.window_manager
        _remove(scene, item)
        busy = []
        record = cp.capture(scene, item["text"], busy=busy, provisional=True)
        if busy and not due and _waiting is item:
            _bubble(scene, item)
            wm.mixar_snapshot_waiting(True)
            return None, max(0.0, min(0.08, item["until"] - time.monotonic()))
        return record, None
    return None, None


def _retry():
    import bpy
    from .session import get_session_manager
    from ..constants import SessionState

    item = _waiting
    if not item or item.get("running"):
        return None
    item["running"] = True
    scene = record = None
    try:
        scene = _scene(item)
        if scene is None or scene.mixie_session_id != item["session"]:
            raise RuntimeError("Original conversation closed")
        # Keep idle polls cheap. At the deadline bypass the readiness hint.
        remaining = item["until"] - time.monotonic()
        try:
            wm = bpy.context.window_manager
            if remaining > 0 and not wm.mixar_snapshot_ready():
                wm.mixar_snapshot_waiting(True)
                item["running"] = False
                return min(remaining, 0.08)
            attempt = True
        except Exception:
            logger.exception("Could not check snapshot readiness")
            attempt = False
        manager = get_session_manager()
        if manager.get_state(scene) != SessionState.IDLE:
            raise RuntimeError("Conversation no longer idle")
        # A tab need not currently own a window. Override just the scene,
        # never select a different tab or retain a window across a tick.
        with ExitStack() as stack:
            record = delay = None
            # Capture needs the override for save handlers. Composer dispatch
            # takes the original scene explicitly even if the override fails.
            with _best_effort("enter Send scene context"):
                stack.enter_context(bpy.context.temp_override(scene=scene))
                if attempt:
                    record, delay = _attempt(scene, item, remaining <= 0)
            if _waiting is not item:
                return None  # load_pre during a save handler
            if delay is not None:
                item["running"] = False
                return delay
            # First capture can give an untitled conversation its session ID.
            expected = record["session_id"] if record else item["session"]
            if ((expected and scene.mixie_session_id != expected)
                    or manager.get_state(scene) != SessionState.IDLE):
                raise RuntimeError("Original conversation changed")
            item["session"] = scene.mixie_session_id
            _deliver(scene, item, record)
    except Exception:
        logger.exception("Deferred Send failed")
        if _waiting is item and not item.get("sent"):
            with _best_effort("remove unsent bubble"):
                _remove(scene, item)
            with _best_effort("restore checkpoint session"):
                refused(scene, record)
                if record and record["session_was_new"]:
                    item["session"] = ""
            with _best_effort("return unsent draft"):
                _return_draft(scene, item)
    if _waiting is item:
        _clear()
    return None


def flush():
    """Another Send ends the grace early. Dispatch in click order."""
    if _waiting and "payload" in _waiting and not _waiting.get("running"):
        _stop_timer()
        _waiting["until"] = 0
        _retry()


def freeze(payload, user_msg):
    """Detach encoded image bytes, model names, project, marks and history."""
    item = _waiting
    with _best_effort("freeze Send payload"):
        item["history"] = [_values(a, _MEDIA) for a in user_msg.attachments]
        if (getattr(payload, "mark_context", None) or {}).get("feedback"):
            from mixar.modules.scribble_mark.core import feedback
            item["feedback"] = feedback.current(_scene(item))
        item["payload"] = deepcopy(payload)
        item["payload"].context_selection = item["context_selection"]
        return True
    _stop_timer()
    _clear()
    return False


def admit(scene, text, operator, *, keep_media=False):
    import bpy
    from . import turn_checkpoints as cp
    global _waiting
    if _waiting:  # Re-entry during a save handler must not replace the first Send.
        return None, False
    with _best_effort("prepare turn checkpoint"):
        busy = []
        record = cp.capture(scene, text, busy=busy, provisional=True)
        if record or not busy:
            return record, False
        from mixar.modules.context_folder.core.attach import context_selection
        _waiting = dict(context_selection=context_selection(scene),
                        scene=scene.session_uid, session=scene.mixie_session_id,
                        id="held_" + uuid.uuid4().hex, text=text,
                        override=operator.message_override, preserve=operator.preserve_composer,
                        options=_values(scene, _OPTIONS),
                        media=[] if keep_media else [_values(a, _MEDIA)
                                                    for a in scene.mixie_chat_pending_attachments],
                        until=time.monotonic() + _GRACE)
        bpy.context.window_manager.mixar_snapshot_waiting(True)
        _bubble(scene, _waiting)
        bpy.app.handlers.load_pre.append(cancel)
        bpy.app.handlers.exit_pre.append(cancel)
        bpy.app.timers.register(_retry, first_interval=0.08)
        return None, True
    # Registration may have failed halfway through. The operator still owns
    # the original draft and will dispatch it inline, exactly once.
    if _waiting:
        _stop_timer()
        with _best_effort("remove temporary Send bubble"):
            _remove(scene, _waiting)
        _clear()
    return None, False
