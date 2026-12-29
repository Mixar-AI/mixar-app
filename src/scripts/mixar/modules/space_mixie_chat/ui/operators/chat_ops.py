# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Mixie Chat Send Message Operator

Core send-message operator for Agent mode with WebSocket streaming.
Generate mode is delegated to generate_ops.py.
"""

from concurrent.futures import ThreadPoolExecutor

import bpy
from bpy.types import Operator

from mixar.config.logging_config import get_logger
from mixar.modules.common.analytics.capture import capture
from mixar.modules.common.analytics.constants import EVENT_MESSAGE_SENT
from mixar.modules.common.analytics.essential_events import capture_agent_message, capture_generate_message
from mixar.modules.common.analytics.journey_events import note_deferred
from mixar.modules.common.i18n import iface_, rpt_

from ...constants import DEV_MODE, MAX_MESSAGE_LENGTH, SessionState
from ...core.performance_metrics import get_metrics
from ...core import (
    get_session_manager,
)
from ...core.attachment_encoding import encode_outgoing_attachments
from ...core.attachment_names import resolve_attachment_names
from ...core.attachment_pairing import legacy_attachment_names, pair_names_with_images
from ...core.composer_send import (
    OutgoingMessage,
    can_compose,
    can_send,
    joins_running_task,
    model_change_pending,
    is_interjection,
    send_user_message,
)
from ...core import held_sends, checkpoint_admission
from ...core.connection_manager import get_connection_manager
from ...core.jsonrpc_client import get_jsonrpc_client
from ...core.ui_utils import redraw_chat_areas
from . import generate_ops

logger = get_logger(__name__)


# Thread pool for parallel image encoding.
# Note: future.result() blocks the main thread, but multiple images encode
# concurrently (max_workers=2). The optimistic UI update (user message +
# loader shown before encoding) provides the real perceived-latency win.
_image_encoder_executor = None


def get_image_encoder():
    """Get or create the image encoding thread pool executor."""
    global _image_encoder_executor
    if _image_encoder_executor is None:
        _image_encoder_executor = ThreadPoolExecutor(
            max_workers=2,
            thread_name_prefix="mixie_image_encoder"
        )
    return _image_encoder_executor


def cleanup_image_encoder():
    """Cleanup executor on module unload."""
    global _image_encoder_executor
    checkpoint_admission.cancel()
    if _image_encoder_executor is not None:
        _image_encoder_executor.shutdown(wait=True, cancel_futures=True)
        _image_encoder_executor = None


def _send_when_handwriting_lands():
    """Re-run the send once Scribble's last recognition request has landed.

    Runs from an app timer (see ``scribble.defer_until_idle``), the same way
    the Enter key reaches the operator, so every pre-flight check runs again
    against the composer as it is NOW — with the transcription in it.
    """
    try:
        if hasattr(bpy.ops.mixie_chat, 'send_message'):
            bpy.ops.mixie_chat.send_message()
    except Exception as e:  # noqa: BLE001
        logger.debug("deferred send after handwriting failed: %s", e, exc_info=True)


class MIXIE_CHAT_OT_send_message(Operator):
    """Send a chat message via WebSocket"""
    bl_idname = "mixie_chat.send_message"
    bl_label = "Send Message"
    bl_options = {'REGISTER'}

    message_override: bpy.props.StringProperty(
        options={'HIDDEN', 'SKIP_SAVE'},
        description="Send shortcut text while preserving the main composer draft",
    )

    preserve_composer: bpy.props.BoolProperty(
        options={'HIDDEN', 'SKIP_SAVE'},
        description="Leave draft text, media, and viewport marks in the composer",
    )

    @classmethod
    def poll(cls, context):
        """Idle, modifying, awaiting input — or busy: the message joins the
        open run, or waits for it (core/held_sends.py). One predicate for
        every send surface."""
        allowed, reason = can_compose(context.scene)
        if not allowed:
            # Signed out while a refused guest session is retried: let the
            # send through so it can say why in the chat (`execute`).
            from .auth_ops import guest_seat_pending
            if guest_seat_pending():
                return True
            cls.poll_message_set(reason)
        return allowed

    def execute(self, context):
        from ...core.attachment_validation import pending_video_attachments
        if self.preserve_composer and not self.message_override.strip():
            return {'CANCELLED'}
        if model_change_pending(context.scene) or (
            not self.preserve_composer and pending_video_attachments(context.scene)
        ):
            self.report({'WARNING'}, can_send(context.scene)[1])
            return {'CANCELLED'}
        metrics = get_metrics()
        metrics.start_timer('send_message_total')

        scene = context.scene
        from mixar.modules.scribble_mark.core import feedback
        if not self.preserve_composer and feedback.current(scene) and scene.mixie_chat_mode != 'AGENT':
            self.report({'WARNING'}, "Switch to Agent to send viewport feedback")
            return {'CANCELLED'}

        if not self.preserve_composer and scene.mixie_chat_mode == 'GENERATE':
            capture_generate_message(context)
            metrics.stop_timer('send_message_total')
            return generate_ops.execute_generate_mode(self, context)

        # Library mode searches locally and renders the results as thumbnails.
        if not self.preserve_composer and scene.mixie_chat_mode == 'LIBRARY':
            from ...core import library_browse
            capture(EVENT_MESSAGE_SENT, {"mode": "library"}, context=context)
            metrics.stop_timer('send_message_total')
            return library_browse.execute_library_mode(self, context)

        if not self.message_override:
            from ...core import voice as voice_input
            if voice_input.defer_send(context):
                metrics.stop_timer('send_message_total')
                return {'CANCELLED'}

        checkpoint_admission.flush()
        session = get_session_manager()
        is_modify = (session.get_state(scene) == SessionState.MODIFYING)
        is_awaiting_input = (session.get_state(scene) == SessionState.AWAITING_INPUT)
        # A turn is streaming and the run is open: this message joins it. The
        # streaming turn's loader and bubbles stay untouched.
        interjecting = is_interjection(scene)
        steering = joins_running_task(scene)
        held = held_sends.is_flushing()  # a queued message: text only, never the composer's media
        keep_media = held or self.preserve_composer
        plain = is_modify or is_awaiting_input or keep_media

        # Wait for handwriting before checking for an empty message.
        if not (is_modify or is_awaiting_input or self.message_override):
            try:
                from ...core import scribble
                from ...core import voice as voice_input
                scribble.flush_pending_ink()
                if scribble.defer_until_idle(_send_when_handwriting_lands):
                    self.report({'INFO'}, "Converting handwriting…")
                    note_deferred(self.bl_idname)
                    metrics.stop_timer('send_message_total')
                    return {'CANCELLED'}
            except Exception as e:  # noqa: BLE001
                # Never lose a message over its optional handwriting.
                logger.debug("scribble flush before send skipped: %s", e, exc_info=True)

        draft = None if keep_media else feedback.current(scene)
        message_text = (self.message_override or scene.mixie_chat_input).strip()
        if draft:
            if draft.live:
                draft.drop_empty_tap(scene)
            if feedback.feedback_images.defer(scene, draft, "SEND"):
                return {'FINISHED'}
            reason = feedback.prepare(scene, context.window_manager, plain, self.message_override)
            if reason:
                self.report({'WARNING'}, reason)
                return {'CANCELLED'}
            message_text = draft.message(scene) or "Review this viewport. Ask before making changes."
        pending_attachments = scene.mixie_chat_pending_attachments

        if not plain:
            try:
                from mixar.modules.scribble_mark.core import chat_bridge
                chat_bridge.flush_for_send(context)
                if not message_text:
                    message_text = chat_bridge.default_message(scene, context.window_manager)
            except Exception:  # Optional ink must never discard the user's words.
                logger.debug("Could not flush viewport ink for send", exc_info=True)

        # An empty Send while the agent's asset picker is up ANSWERS with the
        # selected pick — the best match unless a tile was clicked — exactly
        # as the picker's "Use This Asset" does. Pressing Send (or Enter) on
        # the highlighted tile is how people accept it; it used to warn.
        if not message_text and is_awaiting_input and not self.message_override:
            from ...core import asset_picker
            live = asset_picker.live_asset_picker(scene)
            if live is not None and live.picks:
                selected = getattr(context.window_manager, asset_picker.SELECTED_PROP, "") or ""
                pick = next((p for p in live.picks if p.value == selected), live.picks[0])
                metrics.stop_timer('send_message_total')
                return bpy.ops.mixie_chat.select_slot_action(
                    bubble_id=live.bubble_id, action_value=pick.value)

        if not message_text and (is_modify or is_awaiting_input or len(pending_attachments) == 0):
            self.report({'WARNING'}, "Cannot send empty message")
            return {'CANCELLED'}

        mark_context = None
        if draft:
            try:
                mark_context = feedback.facts.packet(scene, draft)
            except Exception:
                logger.exception("Could not prepare viewport feedback")
                self.report({'WARNING'}, "Could not prepare viewport feedback")
                return {'CANCELLED'}

        project_context = None
        if (scene.mixie_chat_mode == 'ADDON_PROJECT'
            and not (is_modify or is_awaiting_input or self.preserve_composer)):
            if not str(getattr(scene, "mixie_addon_project_id", "") or ""):
                from mixar.modules.addon_project.ui.operators import (
                    ensure_addon_project_ready,
                )
                # Zero-question setup: default root + link, then this SAME
                # send proceeds to build_project_context below.
                if not ensure_addon_project_ready(self):
                    metrics.stop_timer('send_message_total')
                    return {'CANCELLED'}
            try:
                from mixar.modules.addon_project.context import build_project_context
                project_context = build_project_context(scene)
            except Exception as exc:
                self.report({'ERROR'}, getattr(exc, "message", str(exc)))
                metrics.stop_timer('send_message_total')
                return {'CANCELLED'}

        # Mark the user as engaged so the "Hi I'm Mixie" greeting
        # stops re-appearing whenever the message list transiently
        # empties (e.g. moodboard sync growing the bubble past the
        # empty-state height threshold). Resets on new_session.
        scene.mixie_chat_user_has_engaged = True

        # Security: Validate message length to prevent memory/performance issues
        if len(message_text) > MAX_MESSAGE_LENGTH:
            self.report(
                {'WARNING'},
                rpt_("Message too long: {count} chars (max {max})").format(
                    count=len(message_text), max=MAX_MESSAGE_LENGTH)
            )
            return {'CANCELLED'}

        chat_text = (draft.chat_text(scene) or iface_("Viewport feedback")) if draft else message_text
        if DEV_MODE:
            capture_agent_message(context, [] if self.preserve_composer else pending_attachments,
                                  is_modify, is_awaiting_input,
                                  message_bytes=len(message_text.encode('utf-8')))
            return self._execute_dev_mode(context, chat_text)

        connection_manager = get_connection_manager()
        ws_client = get_jsonrpc_client()

        if not connection_manager.is_connected or not ws_client:
            # Signed out with no guest (its retry is pending): the chat says
            # why instead of a bare status-bar error. The draft is kept.
            from .auth_ops import guest_seat_unavailable
            if not guest_seat_unavailable(scene):
                self.report({'ERROR'}, "Not connected to server")
            return {'CANCELLED'}

        if not ws_client.connection_id:
            self.report({'ERROR'}, "WebSocket not ready — no connection ID")
            return {'CANCELLED'}

        # Keep visual feedback intact while a run opens. Ordinary held sends are text-only.
        if not self.message_override and held_sends.should_hold(scene):
            if draft:
                feedback.wait_for_run(scene, draft)
                self.report({'INFO'}, "Feedback queued with its screenshot")
                return {'FINISHED'}
            if not message_text:
                self.report({'WARNING'}, "Add a message to send while Mixie works")
                return {'CANCELLED'}
            held_sends.hold(scene, message_text)
            scene.mixie_chat_input = ""
            redraw_chat_areas()
            self.report({'INFO'}, "Message queued")
            return {'FINISHED'}

        fresh_turn = not (is_modify or is_awaiting_input or interjecting)
        if fresh_turn:
            # Sweep abandoned thumbnails on a fresh turn.
            try:
                from ...core import asset_choice_previews
                asset_choice_previews.cleanup_orphans(scene)
            except Exception:
                pass

        checkpoint, deferred = None, False
        if fresh_turn:
            checkpoint, deferred = checkpoint_admission.admit(
                scene, chat_text, self, keep_media=keep_media)

        # Finalize the annotated previews after preflight. Clean companions
        # belong only to the outgoing encoding list, never the composer/history.
        outgoing_attachments = [] if keep_media else list(pending_attachments)
        if draft:
            outgoing_attachments = feedback.outgoing(scene, draft)
        elif not plain:
            try:
                from mixar.modules.scribble_mark.core import chat_bridge
                mark_context, mark_notes = chat_bridge.prepare_for_send(scene)
                outgoing_attachments = chat_bridge.preview.outgoing_attachments(scene)
                for note in mark_notes:
                    self.report({'INFO'}, rpt_("Marks: {note}").format(note=rpt_(note)))
            except Exception as e:  # noqa: BLE001
                logger.debug("scribble marks skipped on send: %s", e, exc_info=True)

        # The finalized outgoing payload determines usage, not merely opening
        # Sketch or keeping a previously sent drawing in the scene.
        capture_agent_message(context, [] if keep_media else pending_attachments, is_modify,
                              is_awaiting_input, mark_context,
                              message_bytes=len(message_text.encode('utf-8')),
                              interjecting=steering, held=held)

        user_msg = (scene.mixie_chat_messages[-1] if deferred
                    else scene.mixie_chat_messages.add())
        user_msg.sender = 'USER'
        user_msg.text = chat_text

        if not plain:
            # Copy attachments to message history (not for modify/input responses)
            for att in pending_attachments:
                msg_att = user_msg.attachments.add()
                msg_att.image_path = att.image_path
                msg_att.image_source = att.image_source
                msg_att.display_name = iface_("Sketch") if att.scribble_view and not draft else att.display_name

        # Temporary "Thinking..." placeholder (clears a stale loader first);
        # replaced when the first backend slot event creates the real bubble.
        # Modify / input-response turns continue an existing flow, and an
        # interjection answers inside the turn already streaming.
        if fresh_turn and not deferred:
            user_msg = checkpoint_admission.placeholder(scene)

        metrics.start_timer('optimistic_ui_redraw')
        redraw_chat_areas()
        metrics.stop_timer('optimistic_ui_redraw')

        # Encode the outgoing attachments (one slot per attachment, None when
        # skipped) and resolve their stable bpy.data.images names (plus #1268
        # imported object names). Each name then rides with exactly the image
        # it was resolved for — core/attachment_pairing.py — so one skipped
        # image can never shift the labels of the rest.
        encoded_attachments: list = []
        attachment_names: list = []
        imported_object_names: list = []
        if not is_modify and not is_awaiting_input and len(outgoing_attachments) > 0:
            metrics.start_timer('image_encoding_total')
            args = (get_image_encoder(), self.report)
            encoded = (draft.images.encoded(outgoing_attachments, encode_outgoing_attachments, *args)
                       if draft else encode_outgoing_attachments(outgoing_attachments, *args))
            names, imported_object_names = resolve_attachment_names(
                outgoing_attachments
            )
            encoded_attachments = pair_names_with_images(encoded, names)
            attachment_names = legacy_attachment_names(encoded_attachments)
            total_encode_time = metrics.stop_timer('image_encoding_total')
            if encoded_attachments and total_encode_time is not None:
                logger.info(f"Encoded {len(encoded_attachments)} image attachment(s) in {total_encode_time*1000:.1f}ms")

        metrics.start_timer('agent_send')

        # Only the agent needs the per-view targeting details.
        payload = OutgoingMessage(
            text=chat_text,
            feedback_prompt=message_text if draft else None,
            image_attachments=encoded_attachments,
            attachment_names=attachment_names,
            imported_object_names=imported_object_names,
            project_context=project_context,
            mark_context=mark_context,
            user_message=None if deferred else user_msg,
        )
        if deferred and not checkpoint_admission.freeze(payload, user_msg):
            # Keep the live payload and bubble when detaching them failed.
            deferred = False
            user_msg.bubble_id = ""
            user_msg = payload.user_message = checkpoint_admission.placeholder(scene)
        if not deferred:
            success, error = send_user_message(scene, payload)
            if not success:
                checkpoint_admission.refused(scene, checkpoint)
                self.report({'ERROR'}, error)
                metrics.stop_timer('send_message_total')
                return {'CANCELLED'}

        if not self.message_override:
            scene.mixie_chat_input = ""
        metrics.stop_timer('agent_send')

        # The turn's command id is the backend's request id: bind the
        # checkpoint to it so a restore can rewind the conversation too.
        if fresh_turn and not deferred:
            checkpoint_admission.bind(scene, checkpoint, user_msg)

        # Deselect before clear() so the moodboard poll cannot queue the
        # same attachments again while a frozen send waits for capture.
        try:
            from mixar.modules.moodboard.core.chat_sync import (
                deselect_all_moodboard_origin_attachments,
            )
            if not keep_media:
                deselect_all_moodboard_origin_attachments(scene)
        except Exception as e:  # noqa: BLE001
            # Moodboard module may not be loaded — never block the send.
            logger.debug(
                "moodboard deselect on send skipped: %s", e, exc_info=True
            )

        # Settle the marks that just went out and lower the freeze. The marks
        # themselves are KEPT — a follow-up turn refers back to them, and the
        # vertex groups and cameras they name are still live in the scene.
        # Unconditional: sending is the end of the gesture whether or not
        # anything was drawn. Gated on mark_context, arming and then sending
        # without marking left the viewport frozen with no marks to explain it.
        if not plain:
            try:
                from mixar.modules.scribble_mark.core import chat_bridge
                chat_bridge.finish_send(scene)
            except Exception as e:  # noqa: BLE001
                logger.debug("scribble mark settle skipped: %s", e, exc_info=True)

        if not keep_media:
            pending_attachments.clear()

        metrics.start_timer('final_ui_redraw')
        redraw_chat_areas()
        metrics.stop_timer('final_ui_redraw')

        total_time = metrics.stop_timer('send_message_total')
        if total_time:
            logger.info(f"Send message took {total_time*1000:.1f}ms total (with async encoding)")

        self.report({'INFO'}, rpt_("Message queued") if deferred else rpt_("Message sent"))
        return {'FINISHED'}

    def _execute_dev_mode(self, context, message_text: str):
        """Stream a scripted turn through the real slot pipeline without a backend."""
        from ...core.dev_stream import start_demo_stream

        scene = context.scene
        pending_attachments = scene.mixie_chat_pending_attachments

        # Copy any pending attachments onto a user bubble before streaming,
        # matching the live path. start_demo_stream adds the user text bubble.
        if not self.preserve_composer and len(pending_attachments) > 0:
            user_msg = scene.mixie_chat_messages.add()
            user_msg.sender = 'USER'
            user_msg.text = message_text
            for att in pending_attachments:
                msg_att = user_msg.attachments.add()
                msg_att.image_path = att.image_path
                msg_att.image_source = att.image_source
                msg_att.display_name = iface_("Sketch") if att.scribble_view else att.display_name
            start_demo_stream(scene, user_text="")
        else:
            start_demo_stream(scene, user_text=message_text)

        if not self.preserve_composer:
            scene.mixie_chat_input = ""
            pending_attachments.clear()
        redraw_chat_areas()

        logger.debug(f"Dev mode: streaming demo turn for: {message_text[:50]}...")
        return {'FINISHED'}


classes = (
    MIXIE_CHAT_OT_send_message,
)
