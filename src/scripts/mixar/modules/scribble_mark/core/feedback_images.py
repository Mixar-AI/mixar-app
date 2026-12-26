# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Encode frozen pixels once. Workers receive bytes and plain coordinates only."""
import base64
import io
from uuid import uuid4

from . import annotate, freeze


def _encode(raw):
    from mixar.modules.space_mixie_chat.core.attachment_compression import compress_image_bytes
    data, mime = compress_image_bytes(raw) or (raw, 'image/png')
    return base64.b64encode(data).decode('ascii'), mime


def _png(raw, width, height):
    from PIL import Image
    image = Image.frombytes('RGBA', (width, height), raw, 'raw', 'RGBA', 0, -1).convert('RGB')
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', compress_level=1)
    return buffer.getvalue()


def _paint(source, marks, ink, pin_colors):
    frame = annotate.paint(source.result(), marks, ink, pin_colors)
    buffer = io.BytesIO()
    frame.save(buffer, format='PNG', compress_level=1)
    data = buffer.getvalue()
    return data, _encode(data)


def _pack(raw, width, height, name=None):
    import bpy
    image = bpy.data.images.new(name or 'mixar_mark_frame_annotated_' + uuid4().hex[:12],
                                width=width, height=height, alpha=False)
    try:
        image.source = 'FILE'
        image.pack(data=raw, data_len=len(raw))
        return image.name
    except Exception:
        freeze.release(image.name)
        raise


def _pool():
    from mixar.modules.space_mixie_chat.ui.operators.chat_ops import get_image_encoder
    return get_image_encoder()


class Images:
    def __init__(self, frame, pixels=None):
        from concurrent.futures import Future
        self.frame = frame
        if pixels:
            self.source = _pool().submit(_png, *pixels)
        else:
            raw = annotate._source_bytes(freeze.get_image(frame))
            if not raw:
                raise ValueError("Missing viewport pixels")
            self.source = Future()
            self.source.set_result(raw)
        self.clean = _pool().submit(lambda: _encode(self.source.result()))
        self.painted = None
        self.preview = ''

    def update(self, marks):
        if self.painted:
            self.painted.cancel()
        self.painted = None
        if self.preview:
            freeze.release(self.preview)
            self.preview = ''
        if marks:
            ink = tuple(round(c * 255) for c in annotate.sketch_ink_color()[:3])
            from .feedback_theme import pin_colors
            self.painted = _pool().submit(_paint, self.source, list(marks), ink, pin_colors())

    def ready(self):
        return self.clean.done() and (not self.painted or self.painted.done())

    def finalize(self, draft):
        if not self.ready():
            return False
        try:
            self.clean.result()
            if not freeze.get_image(self.frame):
                _pack(self.source.result(), draft.camera['image_w'], draft.camera['image_h'], self.frame)
            if self.painted and not self.preview:
                raw, _ = self.painted.result()
                self.preview = _pack(raw, draft.camera['image_w'], draft.camera['image_h'])
            draft.annotated = self.preview
            return True
        except Exception:
            annotate.logger.warning("Feedback image preparation failed", exc_info=True)
            if self.clean.exception():
                self.clean = _pool().submit(lambda: _encode(self.source.result()))
            self.update(draft.marks)
            return False


def defer(scene, draft, action):
    """Replay one submit after encoding, only while the same draft owns the composer."""
    import bpy
    from . import feedback

    if draft.pending:
        return True
    if draft.live and not draft.marks and action == 'SEND':
        current = draft.images.ensure(bpy.context, draft)
        if not current:
            from mixar.modules.space_mixie_chat.core import scribble
            from mixar.modules.common.i18n import rpt_
            scribble._report_error(scene, rpt_("Could not capture this angle. Try again."))
            return True
        draft.images.update([], clean=current.view)
        draft.images.sync(draft)
    if draft.images.ready():
        return False
    draft.pending = action
    def signature(owner):
        return owner.mixie_chat_input, tuple(a.image_path for a in owner.mixie_chat_pending_attachments)

    expected = signature(scene)

    def poll():
        owner = bpy.context.scene
        if not draft.pending or not owner or feedback.current(owner) is not draft:
            draft.pending = ''
            return None
        if not draft.images.ready():
            return 0.03
        draft.pending = ''
        feedback.redraw(bpy.context, draft)
        if owner.mixie_session_id == draft.session and signature(owner) == expected:
            if action == 'SEND':
                bpy.ops.mixie_chat.send_message()
            else:
                bpy.ops.mixar.feedback_action(action=action)
        return None

    bpy.app.timers.register(poll, first_interval=0.03)
    feedback.redraw(bpy.context, draft)
    return True
