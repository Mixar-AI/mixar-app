# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Magic Select tool: click an object on a Moodboard image to mask it.

One action, one wait. The service needs the image uploaded before it can
segment, but the user never sees that step: the tool activates instantly, the
upload runs in the background, and a click that lands before it finishes is
queued and runs the moment it lands (`core/magic_select_flow.py` owns that
choreography and is unit-tested). Progress is one pulsing marker at the
clicked point plus the workspace status line; terminal failures are toasts.
`Operator.report()` is deliberately absent from every callback: reports from
a timer never reach the screen (see `core/mask_tool_feedback.py`).
"""

import os
import tempfile

import bpy
from bpy.types import Operator

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import rpt_

from ...core import magic_select_flow as flow_mod
from ...core.canvas_context import redraw_moodboard_canvases
from ...core.magic_select_flow import MagicSelectFlow
from ...core.mask_result_card import add_mask_result_card
from ...core.mask_tool_context import mouse_to_image_coords
from ...core.mask_tool_feedback import clear_status, set_status, toast_failure
from ...core.media_utils import is_still_item
from ...core.scene_segment_manager import get_scene_segment_manager
from ...core.segment_overlay import recomposite_display_image

logger = get_logger(__name__)

#: Redraw cadence for the pulsing marker while a click is in flight.
MARKER_PULSE_INTERVAL = 1.0 / 15.0


def _mark_point(state, point) -> None:
    """Mirror the queued/in-flight click for the C++ marker painter."""
    if point is None:
        state.magic_select_has_point = False
        return
    state.magic_select_point_x, state.magic_select_point_y = point
    state.magic_select_has_point = True



def _create_segment(image_name: str, mask_bytes) -> bool:
    """Add the mask to the source's segments and land its result card."""
    scene = bpy.context.scene
    img_item = next(
        (item for item in getattr(scene, "mixie_moodboard_images", ())
         if item.image is not None and item.image.name == image_name),
        None,
    )
    if img_item is None:
        logger.warning("[MagicSelect] %s left the board before its mask landed", image_name)
        return False
    mask_temp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix='_mask.png', delete=False) as f:
            f.write(mask_bytes)
            mask_temp_path = f.name

        mask_img = bpy.data.images.load(mask_temp_path, check_existing=False)
        if mask_img.size[0] == 0 or mask_img.size[1] == 0:
            logger.error("[MagicSelect] Invalid mask dimensions")
            bpy.data.images.remove(mask_img)
            return False

        next_index = len(img_item.segments) + 1
        segment_name = f"Segment {next_index}"
        mask_img.name = f"{img_item.image.name}_{segment_name}_mask"
        mask_img.pack()

        segment = img_item.segments.add()
        segment.mask_image = mask_img
        segment.active = True
        segment.on_result_card = True
        segment.index = next_index
        segment.name = segment_name

        recomposite_display_image(img_item)
        add_mask_result_card(scene, img_item, mask_bytes)
        logger.debug("[MagicSelect] Added %s to image", segment_name)
        return True
    except Exception as e:
        logger.error("[MagicSelect] Failed to create segment: %s", e, exc_info=True)
        return False
    finally:
        if mask_temp_path:
            try:
                os.unlink(mask_temp_path)
            except OSError:
                pass


class MagicSelectSession:
    """One tool activation's jobs, owned by its callbacks, not the operator.

    Blender frees the operator the moment the modal returns, so a click off
    the image (or Esc) used to leave every in-flight callback reading a dead
    ``self``: the upload's queued click and the paid cut-out both died with a
    ``ReferenceError`` and the result never reached the board. Callbacks hold
    this plain object instead. ``exit()`` only ends the choreography (marker,
    status line, pulse): a queued click still runs and a finished cut-out
    still lands its segment and result card.
    """

    def __init__(self, image_name: str, upload_ready: bool):
        self.flow = MagicSelectFlow(upload_ready=upload_ready)
        self.image_name = image_name
        self.exited = False
        self._pulse_running = False

    # -- context ---------------------------------------------------------

    def img_item(self):
        """The source card, by name: board indices shift as cards come and go."""
        scene = bpy.context.scene
        return next(
            (item for item in getattr(scene, "mixie_moodboard_images", ())
             if item.image is not None and item.image.name == self.image_name),
            None,
        )

    @staticmethod
    def _state():
        return bpy.context.scene.mixie_edit_tool_state

    def exit(self) -> None:
        """The tool closed: stop driving its UI, keep the jobs."""
        self.exited = True

    # -- choreography ----------------------------------------------------

    def click(self, point) -> None:
        action = self.flow.click(*point)
        _mark_point(self._state(), point)
        if action == flow_mod.SEGMENT:
            self.segment()
        elif action == flow_mod.UPLOAD:
            self.upload()
        self.sync()

    def sync(self) -> None:
        """Mirror the flow onto the props the painter and QA read."""
        if self.exited:
            return  # a newer activation may own the shared tool state now
        state = self._state()
        state.magic_select_pending = self.flow.pending
        set_status(self.flow.status_text())
        if self.flow.pending:
            self._ensure_pulse()
        redraw_moodboard_canvases()

    def _clear_point(self) -> None:
        if not self.exited:
            _mark_point(self._state(), None)

    def upload(self) -> None:
        img_item = self.img_item()
        if img_item is None:
            self.flow.upload_done(False)
            self._clear_point()
            self.sync()
            return
        self.flow.upload_started()
        get_scene_segment_manager().queue_upload(
            img_item.image, img_item=img_item, on_complete=self._on_upload_complete,
        )

    def _on_upload_complete(self, success, message) -> None:
        had_point = self.flow.point is not None
        action = self.flow.upload_done(success)
        if action == flow_mod.SEGMENT:
            self.segment()
        elif not success:
            self._clear_point()
            logger.error("[MagicSelect] Upload failed: %s", message)
            # After exit, only a click the user is still waiting on is news.
            if not self.exited or had_point:
                toast_failure(message, upload=True)
        self.sync()

    def segment(self) -> None:
        """Queue a cut-out job for the waiting point."""
        flow = self.flow
        click_x, click_y = flow.segment_started()
        img_item = self.img_item()
        if img_item is None:
            logger.warning("[MagicSelect] %s left the board before its cut-out ran",
                           self.image_name)
            flow.segment_done(False)
            self._clear_point()
            self.sync()
            return

        # API uses y=0 at top, Blender View2D uses y=0 at bottom; label 1=include
        points = [{"x": click_x, "y": 1.0 - click_y, "label": 1}]

        def on_complete(success: bool, mask_bytes, message: str):
            """Segmentation result (main thread, via the manager's timer)."""
            self._on_segment_complete((click_x, click_y), success, mask_bytes, message)

        get_scene_segment_manager().request_segmentation(
            image=img_item.image, points=points, on_complete=on_complete,
        )

    def _on_segment_complete(self, point, success, mask_bytes, message) -> None:
        flow = self.flow
        # Lands whether or not the tool is still open: the user paid for it.
        created = bool(success and mask_bytes) and _create_segment(self.image_name, mask_bytes)
        if not created:
            error_msg = message or rpt_("Unknown error")
            if error_msg == "expired":
                # One re-upload per request; a second expiry falls through
                # to a failure toast instead of looping upload → expired.
                if flow.upload_expired(point) == flow_mod.UPLOAD:
                    logger.debug("[MagicSelect] Job expired, re-uploading and retrying...")
                    self.upload()
                    self.sync()
                    return
                error_msg = "The service lost the uploaded image twice. Try again."
            elif success:
                error_msg = "The returned mask could not be read"
            if error_msg != "cancelled":
                logger.warning("[MagicSelect] Segmentation failed: %s", error_msg)
                toast_failure(error_msg)
        action = flow.segment_done(created)
        if action == flow_mod.SEGMENT:
            self.segment()
        elif action == flow_mod.UPLOAD:
            self.upload()
        elif flow.point is None:
            self._clear_point()
        self.sync()

    def _ensure_pulse(self) -> None:
        """Redraw the marker at 15 fps while a click is in flight, then stop."""
        if self._pulse_running:
            return
        self._pulse_running = True

        def tick():
            if self.exited or not self.flow.pending:
                self._pulse_running = False
                return None
            redraw_moodboard_canvases()
            return MARKER_PULSE_INTERVAL

        bpy.app.timers.register(tick, first_interval=MARKER_PULSE_INTERVAL)


class MIXIE_OT_moodboard_magic_select_tool(Operator):
    """Activate Magic Select - click on image to segment object with AI"""
    bl_idname = "mixie.moodboard_magic_select_tool"
    bl_label = "Magic Select Tool"
    bl_description = "Activate Magic Select - click on image to segment object with AI"
    bl_options = {'REGISTER', 'BLOCKING'}

    _session: MagicSelectSession = None

    @classmethod
    def poll(cls, context):
        if not hasattr(context.scene, 'mixie_moodboard_images'):
            return False
        selected = [i for i, img in enumerate(context.scene.mixie_moodboard_images)
                    if img.selected and is_still_item(img)]
        return len(selected) == 1

    def invoke(self, context, event):
        scene = context.scene
        state = scene.mixie_edit_tool_state

        # Preserve the shared legacy segmentation form selection
        from ..sidebar_ui_helpers import focus_segments_panel
        focus_segments_panel(context)

        selected_idx = next(
            (i for i, img in enumerate(scene.mixie_moodboard_images)
             if img.selected and is_still_item(img)),
            -1,
        )
        if selected_idx < 0:
            self.report({'WARNING'}, "No image selected")
            return {'CANCELLED'}

        img_item = scene.mixie_moodboard_images[selected_idx]
        manager = get_scene_segment_manager()

        state.active_tool = 'MAGIC_SELECT'
        state.target_image_index = selected_idx
        state.magic_select_pending = False
        _mark_point(state, None)
        session = MagicSelectSession(img_item.image.name, manager.is_ready(img_item.image))
        self._session = session

        # Warm the upload in the background; the user is never told to wait
        # for it. A click before it lands is queued, not swallowed.
        if session.flow.upload != "ready":
            session.upload()

        set_status(session.flow.status_text())
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        state = context.scene.mixie_edit_tool_state

        if event.type == 'ESC':
            self._cleanup_state(state, context)
            return {'CANCELLED'}

        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            img_rel = mouse_to_image_coords(context, event, state.target_image_index)
            if img_rel is None:
                # Click outside image - deactivate tool like ESC. Work already
                # started keeps going and lands (MagicSelectSession).
                self._cleanup_state(state, context)
                return {'CANCELLED'}
            self._session.click(img_rel)
            return {'RUNNING_MODAL'}

        return {'PASS_THROUGH'}

    def _cleanup_state(self, state, context):
        """End the tool's UI; its session's jobs carry on without it."""
        if self._session is not None:
            self._session.exit()
            self._session = None
        state.active_tool = 'NONE'
        state.target_image_index = -1
        state.magic_select_pending = False
        _mark_point(state, None)
        clear_status()
        if context.area:
            context.area.tag_redraw()


classes = (
    MIXIE_OT_moodboard_magic_select_tool,
)
