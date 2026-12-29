# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""One command choice point for composed messages, interjections and answers."""
from dataclasses import dataclass
from typing import Optional

from mixar.modules.common.i18n import n_

from ..constants import SessionState, STATE_LABELS, VIDEO_ATTACHMENT_REJECTED
from .attachment_validation import pending_video_attachments
from .chat_payloads import image_block
from .session import get_session_manager


@dataclass
class OutgoingMessage:
    """A composed send. ``image_attachments`` are the paired image dicts
    (``{"base64", "mime_type"[, "name"]}``, core/attachment_pairing.py);
    ``attachment_names`` is the legacy list derived from those same pairs."""
    text: str
    image_attachments: Optional[list] = None
    attachment_names: Optional[list] = None
    imported_object_names: Optional[list] = None
    project_context: Optional[dict] = None
    mark_context: Optional[dict] = None
    user_message: object = None
    context_selection: tuple | None = None
    feedback_prompt: str | None = None


def model_change_pending(scene):
    """A hosted pick or an island key pause / resume / switch is saving: a
    message sent now would go out on neither the old nor the new model (a
    resume's re-PUT lands while the mirror still reads inactive, so the turn
    would leave keyless)."""
    from mixar.modules.byok.core import credential_state
    from mixar.modules.byok.core.preference_state import mutation_pending
    return (getattr(scene, 'mixie_chat_mode', '') not in {'GENERATE', 'LIBRARY'}
            and (mutation_pending() or bool(credential_state.pending())))


def _blocked(scene):
    """A refusal that holds whatever the agent is doing ('' when none)."""
    if pending_video_attachments(scene):
        return VIDEO_ATTACHMENT_REJECTED
    if model_change_pending(scene):
        from mixar.modules.byok.core.preference_state import PENDING_MESSAGE
        return PENDING_MESSAGE
    from .turn_checkpoints import rewind_in_flight
    if rewind_in_flight():
        return n_('Restoring a checkpoint…')
    return ''


def can_send(scene):
    """Whether a message can go on the wire NOW."""
    reason = _blocked(scene)
    if reason:
        return False, reason
    session = get_session_manager()
    state = session.get_state(scene)
    if state in (SessionState.IDLE, SessionState.MODIFYING, SessionState.AWAITING_INPUT):
        return True, ''
    if state == SessionState.BUSY and session.run_open(scene):
        return True, ''
    return False, STATE_LABELS.get(state, n_('Agent is not connected'))


def can_compose(scene):
    """The composer's Send: ``can_send``, plus a busy turn whose run is not
    open yet, whose message is held until it can go (core/held_sends.py).
    So Send never greys out just because the agent is working."""
    allowed, reason = can_send(scene)
    if not allowed and not _blocked(scene):
        from .held_sends import should_hold
        if should_hold(scene):
            return True, ''
    return allowed, reason


def is_interjection(scene):
    session = get_session_manager()
    return session.get_state(scene) == SessionState.BUSY and session.run_open(scene)


def joins_running_task(scene):
    """The message joins work already under way: an interjection, or a send
    while the turn is idle but the run's workers are still building."""
    session = get_session_manager()
    return session.run_open(scene) and session.get_state(scene) in (
        SessionState.BUSY, SessionState.IDLE)


def send_user_message(scene, msg):
    from mixar.modules.common.agent_rpc.client import get_client
    from .turn_transport import create_turn_handler
    from .question_ref import pending_question_ref, pending_interrupt_id
    from .rules import compose_wire_message, mark_rules_sent
    allowed, reason = can_send(scene)
    if not allowed:
        return False, reason
    try:
        client = get_client()
    except Exception as exc:
        return False, str(exc)
    session = get_session_manager()
    state = session.get_state(scene)
    if state == SessionState.IDLE:
        # A tab's first prompt names it (parallel scenes): done BEFORE the turn
        # handler exists, so nothing is keyed on the old default name.
        from .scene_naming import auto_name_tab
        auto_name_tab(scene, msg.text)
    handler = create_turn_handler(scene_name=scene.name)
    interjecting = is_interjection(scene)
    if state in (SessionState.MODIFYING, SessionState.AWAITING_INPUT):
        ok = handler.start_input_stream(
            session_id=session.get_session_id(scene),
            action='modify' if state == SessionState.MODIFYING else 'respond',
            text=msg.text, question_ref=pending_question_ref(scene),
            user_message=msg.user_message,
            interrupt_id=pending_interrupt_id(scene), attachments=[image_block(img) for img in (msg.image_attachments or [])],
        )
        if ok:
            session.set_state(scene, SessionState.BUSY)
            session.clear_streaming()
        return ok, '' if ok else n_('Failed to send input')
    wire_message = compose_wire_message(scene, msg.feedback_prompt or msg.text)
    sid = session.get_session_id(scene) if state == SessionState.BUSY else session.start_session(scene, msg.text)
    ok = handler.start_stream(
        message=wire_message, instance_id=client.connection_id, session_id=sid,
        plan_required=getattr(scene, 'mixie_chat_plan_enabled', True),
        execution_required=True, approval_required=True,
        image_attachments=msg.image_attachments, attachment_names=msg.attachment_names,
        imported_object_names=msg.imported_object_names,
        project_context=msg.project_context, mark_context=msg.mark_context,
        user_message=msg.user_message, interjecting=interjecting,
        context_selection=msg.context_selection,
        # The composer's Auto switch. Read here, on the ONE path a fresh turn
        # and an interjection share, so both carry it; an input answer
        # (start_input_stream above) is not a turn and never does.
        auto_mode=bool(getattr(scene, 'mixie_chat_auto_mode', False)),
    )
    if ok:
        mark_rules_sent(scene)
    return ok, '' if ok else n_('Failed to send message')
