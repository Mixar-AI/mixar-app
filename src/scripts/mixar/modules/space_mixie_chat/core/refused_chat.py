# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""A chat whose session the server refused: keep it in History and carry the
message over to a new chat. Called by ``turn_transport``, which knows the
refusal (``_session_unavailable``) and allows one resend."""
import uuid

from mixar.config.logging_config import get_logger
from mixar.modules.byok.constants import BYOK_TURN_ACCOUNT_FIELD, BYOK_TURN_KEY_FIELD

from . import attachment_upload, chat_history, checkpoint_admission, held_sends, turn_checkpoints
from .chat_serializer import restore_propgroup, snapshot_propgroup

logger = get_logger(__name__)


def restart(scene, payload, command_id, backup, context_selection=None):
    """Move the refused chat to History and send this message once more, in a
    new chat. False when the old chat could not be kept: nothing is cleared
    then, and the refusal is shown like any other. ``context_selection``: the
    folders chosen when the message was sent, as for the other resends."""
    import bpy
    from mixar.modules.common.i18n import iface_
    from ..ui.operators.session_ops import start_new_chat
    from .message_helpers import add_agent_message, add_turn_placeholder
    from .session import get_session_manager
    from .turn_transport import create_turn_handler

    # Messages queued meanwhile go back in front of the draft.
    held_sends.restore(scene)
    try:
        kept = _archive(scene, command_id)
    except Exception:  # noqa: BLE001
        logger.exception("The refused chat could not be saved to History")
        kept = False
    if kept is False:
        return False
    # New Chat invalidates RNA references. Carry only this outgoing bubble.
    snapshot = next((snapshot_propgroup(item) for item in scene.mixie_chat_messages
                     if item.sender == 'USER' and item.bubble_id == command_id), None)
    _drop_checkpoint(payload['session_id'], command_id)
    start_new_chat(scene, foreign=True)
    # Like the composer: before the user bubble. This mints the new session id.
    with bpy.context.temp_override(scene=scene):
        checkpoint = turn_checkpoints.capture(scene, (snapshot or {}).get('text', ''))
    scene.mixie_chat_user_has_engaged = True
    if snapshot is not None:
        restore_propgroup(scene.mixie_chat_messages.add(), snapshot)
    if kept:
        # Below the message: above it, the notice is scrolled out of view.
        add_agent_message(scene, iface_("This chat could not be continued, so I started a new one. "
                                        "The old chat is in History."), local_notice=True)
    retry = dict(payload)
    for field in (BYOK_TURN_KEY_FIELD, BYOK_TURN_ACCOUNT_FIELD, 'folder_context'):
        retry.pop(field, None)
    attachment_upload.restore(retry, backup)
    retry['session_id'] = get_session_manager().start_session(scene, retry.get('message', ''))
    add_turn_placeholder(scene)
    handler = create_turn_handler(scene.name)
    handler._send('chat', retry, retry_of=command_id, context_selection=context_selection)
    # Also tells the user when the snapshot was skipped.
    checkpoint_admission.bind(scene, checkpoint, None)
    return True


def _archive(scene, outgoing_id: str):
    """Keep a chat whose session the server refused, before it is cleared.

    The refusal reads the same for another account's chat and for the
    owner's own (the server could not read who owns it, or the same person
    came back under a new identity), so the text must survive; but another
    account's session id must never enter this account's History. The copy is
    filed under a NEW id the server has never seen: reopening it shows the
    text, and the next message starts a new conversation under that id. A
    chat this account already has in History keeps its one entry and its id.

    ``outgoing_id`` is the refused message's bubble id: it moves to the new
    chat and is left out. Returns None when there was nothing to keep, False
    when the chat could not be written.
    """
    messages = [msg for msg in scene.mixie_chat_messages
                if getattr(msg, "bubble_id", "") != outgoing_id]
    if not any(getattr(msg, "sender", "") == "USER" for msg in messages):
        return None
    snapshot = chat_history._sanitize_snapshot([snapshot_propgroup(msg) for msg in messages])
    visible = chat_history.list_sessions(getattr(scene, "mixie_chat_user_id", "") or "")
    if any(_holds(meta, snapshot) for meta in visible):
        return True  # e.g. the same shared file opened twice
    session_id = getattr(scene, "mixie_session_id", "") or ""
    if all(meta.get("session_id") != session_id for meta in visible):
        session_id = str(uuid.uuid4())
        for msg in snapshot:
            # These address the refused run or its response on the server.
            msg.update(interrupt_id="", question_ref="", export_request_id="",
                       feedback_visible=False)
    return chat_history.write_record(scene, snapshot, session_id)


def _holds(meta: dict, snapshot: list) -> bool:
    """True when the archived chat starts with exactly these messages."""
    if (meta.get("message_count") or 0) < len(snapshot):
        return False

    def identity(messages):
        return [(m.get("bubble_id"), m.get("text"), m.get("content")) for m in messages]
    record = chat_history.load_session(meta.get("session_id") or "") or {}
    return identity(record.get("messages", [])[:len(snapshot)]) == identity(snapshot)


def _drop_checkpoint(session_id: str, request_id: str) -> None:
    """Forget the snapshot of a turn the server refused to run in this session."""
    try:
        for record in turn_checkpoints.list_checkpoints(session_id):
            if record.get("request_id") == request_id:
                turn_checkpoints._drop_record(session_id, record)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Refused turn's checkpoint kept: {e}")
