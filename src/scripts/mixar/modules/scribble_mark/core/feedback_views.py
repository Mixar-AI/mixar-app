# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Group global pin IDs by the camera that saw them. Never move the user's scene."""
from types import SimpleNamespace
from uuid import uuid4

from mixar.modules.common.i18n import iface_
from . import feedback_context as facts, feedback_images, freeze, freeze_session


def pose(rv):
    return dict(view_perspective=rv.view_perspective, view_distance=rv.view_distance,
                view_location=tuple(rv.view_location), view_rotation=tuple(rv.view_rotation),
                view_camera_zoom=rv.view_camera_zoom, view_camera_offset=tuple(rv.view_camera_offset))


def signature(rv):
    return tuple(facts.matrix_values(rv.perspective_matrix))


def _record(context, area, region, rv, frame, pixels=None):
    return SimpleNamespace(view='feedback:' + frame, frame=frame, annotated='', pose=pose(rv),
                           camera=facts.camera(area, region, rv), matrix=signature(rv),
                           info=facts.snapshot(context, rv), marks=[],
                           images=feedback_images.Images(frame, pixels))


class Views:
    def __init__(self, rv):
        self.records = {}
        self.owner = 'feedback:' + uuid4().hex[:12]
        self.buffer = None
        self.request = self.last_camera = signature(rv)
        self.changed_at = 0

    def match(self, matrix):
        return next((v for v in self.records.values() if v.matrix == matrix), None)

    def current_key(self, rv):
        record = self.match(signature(rv))
        return record.view if record else None

    def warm(self, region, rv):
        """Read one settled display before painting any Feedback chrome, never during a drag."""
        if self.request is None:
            return
        key, self.request = self.request, None
        if key != signature(rv):
            return
        try:
            import gpu
            x, y, w, h = gpu.state.viewport_get()
            if (w, h) != (region.width, region.height):
                return
            fb = gpu.state.active_framebuffer_get()
            raw = memoryview(fb.read_color(x, y, w, h, 4, 0, 'UBYTE')).tobytes()
            if len(raw) == w*h*4 and raw:
                self.buffer = key, (raw, w, h)
        except (AttributeError, BufferError, TypeError, ValueError, RuntimeError):
            # Some backends cannot expose the framebuffer to Python. Fall back
            # to the existing native region capture when a mark is actually made.
            self.buffer = None

    def ensure(self, context, draft):
        window, area, region = freeze_session.resolve(context, draft.area, draft.region)
        if not region or freeze.window_resizing(context):
            return None
        rv = area.spaces.active.region_3d
        key = signature(rv)
        record = self.match(key)
        if record:
            return record
        pixels = self.buffer[1] if self.buffer and self.buffer[0] == key else None
        self.request = self.buffer = None
        frame = 'mixar_mark_frame_' + uuid4().hex[:12]
        if pixels is None:
            frame = freeze.capture_region_still(context, window, area, region, frame, display=True)
            if not frame:
                return None
        try:
            record = _record(context, area, region, rv, frame, pixels)
        except Exception:
            freeze.release(frame)
            feedback_images.annotate.logger.warning("Could not retain feedback view", exc_info=True)
            return None
        self.records[record.view] = record
        return record

    def recall(self, context, draft, index):
        """Return to a note's framing from Comments without touching any camera datablock."""
        if not index:
            return
        record = self.records[draft.marks[index-1]['view']]
        _, area, region = freeze_session.resolve(context, draft.area, draft.region)
        if not region:
            return
        space = area.spaces.active
        rv = space.region_3d
        if signature(rv) == record.matrix:
            return
        if space.lock_camera and 'CAMERA' in (rv.view_perspective, record.pose['view_perspective']):
            return
        for name, value in record.pose.items():
            setattr(rv, name, value)
        rv.update()
        # Round trips through a quaternion can differ by a few float ulps.
        current = signature(rv)
        if all(abs(x-y) < 1e-4 for x, y in zip(current, record.matrix)):
            record.matrix = current
        region.tag_redraw()

    def update(self, marks, clean=None):
        """Drop unused angles on retarget and Undo. Repaint only the groups that changed."""
        groups = {}
        for mark in marks:
            groups.setdefault(mark['view'], []).append(mark)
        if not groups:
            groups[clean or next(iter(self.records))] = []
        for key in list(self.records):
            if key not in groups:
                self._release(self.records.pop(key))
        self.records = {key: self.records[key] for key in groups}
        for key, group in groups.items():
            record = self.records[key]
            if record.marks != group:
                record.marks = group
                record.images.update(group)

    def sync(self, draft):
        first = next(iter(self.records.values()))
        draft.view, draft.frame, draft.annotated = first.view, first.frame, first.annotated
        draft.camera, draft.info = first.camera, first.info
        draft.matrix = list(first.matrix)

    def ready(self):
        return all(v.images.ready() for v in self.records.values())

    def finalize(self, draft):
        if not self.records:
            return False
        for record in self.records.values():
            if not record.images.finalize(record):
                return False
        self.sync(draft)
        return True

    def attach(self, scene, draft, limit):
        pending = scene.mixie_chat_pending_attachments
        slots = [i for i, a in enumerate(pending) if a.scribble_view == self.owner]
        if len(pending) - len(slots) + len(self.records) > limit or not self.finalize(draft):
            return False
        for i in reversed(slots[len(self.records):]):
            pending.remove(i)
        for index, record in enumerate(self.records.values()):
            att = pending[slots[index]] if index < len(slots) else pending.add()
            att.image_source = 'BLEND_DATA'
            att.scribble_view = self.owner
            att.display_name = (iface_("Viewport feedback") if len(self.records) == 1 else
                                iface_("View {number}").format(number=index + 1))
            att.image_path = record.annotated or record.frame
        return True

    def encoded(self, attachments, encode, executor, report):
        """All view images lead the request. Leave ordinary references in their own order."""
        result = []
        for record in self.records.values():
            images = record.images
            result.append(images.painted.result()[1] if images.painted else images.clean.result())
        if len(self.records) == 1:
            first = next(iter(self.records.values()))
            if first.annotated and len(attachments) > 1 and attachments[1].image_path == first.frame:
                result.append(first.images.clean.result())
        return result + encode(attachments[len(result):], executor, report)

    @staticmethod
    def _release(record):
        if record.images.painted:
            record.images.painted.cancel()
        record.images.clean.cancel()
        if record.images.preview:
            freeze.release(record.images.preview)
        freeze.release(record.frame)

    def release(self):
        self.buffer = None
        for record in self.records.values():
            self._release(record)

    def sent(self):
        self.buffer = None
        # History owns the annotated frames. Keep only the first clean view for Before.
        for record in list(self.records.values())[1:]:
            freeze.release(record.frame)
