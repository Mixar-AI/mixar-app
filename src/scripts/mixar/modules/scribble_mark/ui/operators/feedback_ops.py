# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""One viewport, one draft. No persistent cameras, groups or scene selection changes."""
import time

import bpy
from bpy.types import Operator

from mixar.modules.common.i18n import rpt_
from mixar.modules.scribble_mark.core import (
    feedback, feedback_controls, feedback_draw, feedback_pins, freeze, freeze_session,
    island, marks, overlay, prompt_input,
)
from mixar.modules.scribble_mark.core import feedback_navigation as navigation
from mixar.modules.scribble_mark.core.drawer_guard import DrawerGuard
from mixar.modules.scribble_mark.core.push_to_talk import HoldToTalk
from mixar.modules.scribble_mark.core.stroke_capture import StrokeBuffer
from mixar.modules.space_mixie_chat.constants import MAX_ATTACHMENTS_PER_MESSAGE
from mixar.modules.space_mixie_chat.core import scribble, voice


def _viewport(context):
    area = context.area
    if area and area.type == 'VIEW_3D':
        region = next((r for r in area.regions if r.type == 'WINDOW'), None)
        return context.window, area, region
    return freeze_session.find_view3d(context)


def _redraw_header(area):
    if area:
        for region in area.regions:
            if region.type == 'HEADER':
                region.tag_redraw()


def _convert(scene, draft):
    if not draft.writing or feedback.busy():
        return
    index, strokes = draft.active, draft.writing_strokes
    draft.writing = False
    draft.writing_strokes = []
    overlay.set_live_strokes([])
    if not strokes:
        return

    def deliver(owner, text, error):
        if (feedback.current(owner) is not draft or draft.active != index
                or draft.session != owner.mixie_session_id or not draft.live):
            return
        if error or not text:
            draft.writing = True
            draft.writing_strokes = strokes
            overlay.set_live_strokes(strokes)
            if error:
                scribble._report_error(owner, error)
        else:
            scribble._append_recognized(owner, text)
        feedback.redraw(bpy.context, draft)

    left, bottom, w, h = feedback_draw.writing_area(draft, overlay.ui_scale())
    scribble.submit_strokes(scene, {
        'w': w, 'h': h,
        'strokes': [[(x-left, y-bottom, 1.0) for x, y in line] for line in strokes],
    }, deliver=deliver)


class MIXAR_OT_viewport_feedback(Operator):
    bl_idname = "mixar.viewport_feedback"
    bl_label = "Feedback"
    bl_description = "Send this view to Mixie. Tap or circle a part to add a note"

    def invoke(self, context, event):
        scene, wm = context.scene, context.window_manager
        if (wm.mixar_feedback_armed or marks.has_drafts(scene) or feedback.busy()
                or scribble.is_canvas_open(wm)):
            self.report({'WARNING'}, "Finish the current feedback or recording first")
            return {'CANCELLED'}
        if feedback.current(scene):
            island.reveal_draft(context)
            self.report({'INFO'}, "Send or remove the current feedback preview first")
            return {'CANCELLED'}
        if len(scene.mixie_chat_pending_attachments) >= MAX_ATTACHMENTS_PER_MESSAGE:
            self.report({'WARNING'}, "Remove an attachment to make room for feedback")
            return {'CANCELLED'}
        window, area, region = _viewport(context)
        if (not region or window.scene != scene or freeze.window_resizing(context)
                or area.spaces.active.region_quadviews):
            self.report({'WARNING'}, "Choose a single 3D viewport in this scene")
            return {'CANCELLED'}
        self.guard = DrawerGuard()
        if not self.guard.suspend(context, window, area, region):
            return {'CANCELLED'}
        self.timer = None
        self.next_check = 0
        self.draft = None
        try:
            with context.temp_override(window=window, area=area, region=region):
                wm.mixar_bubble_tab = 'AGENT'
                scribble.release_composer()
                draft = self.draft = feedback.Draft(context, area, region, area.spaces.active.region_3d)
                draft.start(scene)
                self.ink = StrokeBuffer(1, 512)
                self.talk = HoldToTalk(on_status=overlay.tag_redraw)
                overlay.reset()
                overlay.set_target(draft.area, draft.region)
                wm.mixar_feedback_armed = True
                _redraw_header(area)
                from mixar.modules.common.notifications.core.qa_targets import overlay_providers
                overlay_providers.add(feedback_draw.qa_targets)
                overlay.install()
                self.timer = wm.event_timer_add(.1, window=window)
                if not wm.modal_handler_add(self):
                    raise RuntimeError("could not register feedback")
                feedback.redraw(context, draft)
        except Exception as exc:
            if self.draft:
                feedback.discard(scene, wm)
            self._finish(context)
            self.report({'ERROR'}, rpt_("Could not capture feedback: {error}").format(error=exc))
            return {'CANCELLED'}
        island.minimize()
        return {'RUNNING_MODAL'}

    def _finish(self, context):
        wm = context.window_manager
        if self.timer:
            wm.event_timer_remove(self.timer)
            self.timer = None
        wm.mixar_feedback_armed = False
        from mixar.modules.common.notifications.core.qa_targets import overlay_providers
        overlay_providers.discard(feedback_draw.qa_targets)
        overlay.remove()
        self.guard.restore(context)
        if self.draft:
            _, area, _ = freeze_session.resolve(context, self.draft.area, self.draft.region)
            _redraw_header(area)
            feedback.redraw(context, self.draft)

    def cancel(self, context):
        if feedback.current(context.scene) is self.draft:
            feedback.discard(context.scene, context.window_manager)
        self._finish(context)

    def modal(self, context, event):
        try:
            return self._handle(context, event)
        except Exception as exc:
            self.cancel(context)
            self.report({'ERROR'}, rpt_("Feedback stopped: {error}").format(error=exc))
            return {'CANCELLED'}

    def _dispatch(self, code):
        if code.startswith("NOTE_"):
            bpy.ops.mixar.feedback_action(action="SELECT", index=int(code[5:]))
        else:
            bpy.ops.mixar.feedback_action(action=code)

    def _handle(self, context, event):
        draft, scene = self.draft, context.scene
        wm = context.window_manager
        if not draft.live:
            self._finish(context)
            return {'FINISHED'}

        window, area, region = freeze_session.resolve(context, draft.area, draft.region)
        if scene.session_uid != draft.uid or scene.mixie_session_id != draft.session:
            owner = next((s for s in bpy.data.scenes if s.session_uid == draft.uid), None)
            if owner and feedback.current(owner) is draft:
                feedback.discard(owner, wm)
            self._finish(context)
            return {'CANCELLED'}
        if event.type == 'ESC' and event.value == 'PRESS' and event.is_repeat:
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type != 'ESC':
            draft.confirm_discard = False
        if (not wm.mixar_feedback_armed or not region or
                (region.width, region.height) != (draft.camera['image_w'], draft.camera['image_h'])):
            if freeze.window_resizing(context):
                return {'PASS_THROUGH'}
            # A resize must not turn an untouched view or an empty click into a chat image.
            draft.drop_empty_tap(scene)
            if not draft.marks and scene.mixie_chat_input == draft.original and not draft.adjust:
                self.cancel(context)
                return {'CANCELLED'}
            if not draft.preview(scene):
                if not draft.images.ready():
                    return {'PASS_THROUGH'}
                feedback.discard(scene, wm)
                self.report({'WARNING'}, "Could not prepare feedback preview")
            self._finish(context)
            island.reveal_draft(context)
            return {'FINISHED'}

        inside = overlay.point_in_region(region, event.mouse_x, event.mouse_y)
        if draft.waiting or draft.pending:
            if event.type == 'ESC' and event.value == 'PRESS':
                draft.waiting = False
                draft.pending = ''
                feedback.redraw(context, draft)
            return {'PASS_THROUGH'} if event.type == 'TIMER' else {'RUNNING_MODAL'}
        if not draft.before and not draft.writing and self.talk.handle(context, event, inside):
            return {'RUNNING_MODAL'}
        if event.type == 'TIMER':
            if time.monotonic() >= self.next_check:
                self.next_check = time.monotonic() + .08
                navigation.tick(context, draft, area, region)
            return {'PASS_THROUGH'}
        if (inside and event.type in navigation.NAVIGATION and not self.ink.drawing and
                not draft.before and not draft.writing and not draft.bar.drag):
            if navigation.navigate(draft, area, scene):
                return {'PASS_THROUGH'}
            self.report({'INFO'}, "Unlock the camera to navigate during feedback")
            return {'RUNNING_MODAL'}
        point = (float(event.mouse_x-region.x), float(event.mouse_y-region.y))
        bar = draft.bar
        if (self.ink.drawing and event.value == 'PRESS' and
                (event.type == 'ESC' or (event.type == 'Z' and (event.ctrl or event.oskey)))):
            self.ink.clear()
            overlay.set_live_strokes(draft.writing_strokes)
            overlay.tag_redraw()
            return {'RUNNING_MODAL'}
        if not self.ink.drawing:
            if event.type in {'MOUSEMOVE', 'LEFTMOUSE', 'RIGHTMOUSE', 'ESC', 'WINDOW_DEACTIVATE'}:
                geometry = feedback_controls.layout(draft, area, region, overlay.ui_scale())
                last = bar.hover, bar.drag, bar.menu, bar.position
                consumed = bar.pointer(geometry, event, point, self._dispatch)
                if bar.menu == 'COMMENTS' and last[2] != bar.menu and not feedback.busy():
                    draft.drop_empty_tap(scene)
                if last != (bar.hover, bar.drag, bar.menu, bar.position):
                    overlay.tag_redraw()
                if consumed:
                    if draft.hover_target:
                        draft.hover_target = None
                        overlay.tag_redraw()
                    return {'RUNNING_MODAL'}
            elif bar.menu and event.value == 'PRESS':
                bar.dismiss()
                overlay.tag_redraw()

        if (not inside or event.type in {'LEFTMOUSE', 'WINDOW_DEACTIVATE'}) and draft.hover_target:
            draft.hover_target = None
            overlay.tag_redraw()
        if event.type == 'ESC' and event.value == 'PRESS':
            self._dispatch("ESCAPE")
            if not draft.live:
                self._finish(context)
                return {'FINISHED'}
            return {'RUNNING_MODAL'}
        # The normal viewport header is still accessible outside the toolbar.
        if 'MOUSE' in event.type and not self.ink.drawing and (not inside or any(
                r.type == 'HEADER' and overlay.point_in_region(r, event.mouse_x, event.mouse_y)
                for r in area.regions)):
            return {'PASS_THROUGH'}
        if draft.before:
            return {'RUNNING_MODAL'}
        if not inside and not self.ink.drawing:
            return {'PASS_THROUGH'}
        if event.value == 'PRESS' and not self.ink.drawing:
            if event.type in {'RET', 'NUMPAD_ENTER'} and (draft.writing or not event.shift):
                if not event.is_repeat:
                    if draft.writing:
                        _convert(scene, draft)
                    elif event.ctrl or event.oskey:
                        bpy.ops.mixar.feedback_action(action='SEND')
                    elif not event.alt:
                        draft.save_comment(scene)
                    feedback.redraw(context, draft)
                return {'RUNNING_MODAL'}
            if event.type == 'Z' and (event.ctrl or event.oskey):
                self._dispatch('UNDO')
                return {'RUNNING_MODAL'}
            if event.type == 'TAB' and not feedback.busy() and not draft.writing:
                draft.select(scene, (draft.active + 1) % len(draft.text))
                draft.images.recall(context, draft, draft.active)
                feedback.redraw(context, draft)
                return {'RUNNING_MODAL'}
            if not draft.writing and prompt_input.handle(context, event, self.report):
                draft.saved = False
                overlay.tag_redraw()
                return {'RUNNING_MODAL'}

        if event.type == 'MOUSEMOVE' and not self.ink.drawing and not draft.writing:
            navigation.hover(context, draft, area, region, point)
        if draft.writing:
            x, y, w, h = feedback_draw.writing_area(draft, overlay.ui_scale())
            clipped = min(x+w, max(x, point[0])), min(y+h, max(y, point[1]))
            if clipped != point and not self.ink.drawing:
                return {'RUNNING_MODAL'}
            point = clipped
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            if not (draft.writing or draft.retarget or feedback.busy()):
                layout = feedback_draw.pin_layout(draft, area, region, overlay.ui_scale())
                index = feedback_pins.at(layout, point)
                if index:
                    draft.select(scene, index)
                    feedback.redraw(context, draft)
                    return {'RUNNING_MODAL'}
                card = feedback_draw.editor_rect(draft, area, region, layout, overlay.ui_scale(),
                                                 geometry.bounds)
                if card:
                    x, y, w, h = card
                    if x <= point[0] <= x+w and y <= point[1] <= y+h:
                        return {'RUNNING_MODAL'}
            if scribble.is_busy():
                self.report({'INFO'}, "Finishing handwriting")
            else:
                self.ink.begin(point)
                overlay.set_live_strokes(draft.writing_strokes + self.ink.strokes)
        elif self.ink.drawing and event.type in {'MOUSEMOVE','INBETWEEN_MOUSEMOVE'}:
            self.ink.extend(point, 2 * overlay.ui_scale())
        elif self.ink.drawing and event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            self.ink.end(time.monotonic())
            points = self.ink.take()[0]
            if draft.writing:
                if len(draft.writing_strokes) < 48:
                    draft.writing_strokes.append(points)
            else:
                added = draft.add(context, region, area.spaces.active.region_3d, points)
                if added is None:
                    self.report({'WARNING'}, "Could not capture this angle. Try again.")
                elif not added:
                    self.report({'INFO'}, "Send these notes before adding more")
            overlay.set_live_strokes(draft.writing_strokes)
        else:
            return {'RUNNING_MODAL'}
        overlay.tag_redraw()
        return {'RUNNING_MODAL'}


class MIXAR_OT_feedback_action(Operator):
    bl_idname = "mixar.feedback_action"
    bl_label = "Edit viewport feedback"
    action: bpy.props.StringProperty(options={'SKIP_SAVE'})
    index: bpy.props.IntProperty(options={'SKIP_SAVE'})

    bl_options = {'INTERNAL'}

    def execute(self, context):
        scene = context.scene
        draft = feedback.current(scene)
        if not draft or not draft.live or draft.waiting or draft.pending:
            return {'CANCELLED'}
        action = self.action
        if action == "VOICE" and not (draft.writing or draft.before or scribble.is_busy()):
            draft.saved = False
            voice.toggle(context)
            overlay.tag_redraw()
            return {'FINISHED'}
        if action == "SEND":
            from mixar.modules.space_mixie_chat.ui.properties.chat_props import _execute_send_message
            _execute_send_message()
            return {'FINISHED'}
        if feedback.busy():
            self.report({'INFO'}, "Finish speaking or writing first")
            return {'CANCELLED'}
        if action == "ESCAPE" and draft.writing:
            action = "CANCEL_INK"
        if action == "DISCARD":
            feedback.discard(scene, context.window_manager)
        elif action == "ESCAPE":
            if draft.bar.menu or draft.bar.drag:
                draft.bar.dismiss()
            elif draft.retarget:
                draft.retarget = False
            elif draft.before:
                draft.before = False
            elif draft.active or scene.mixie_chat_input != draft.text[0]:
                draft.cancel_comment(scene)
            elif not draft.confirm_discard and (draft.marks or draft.text[0] != draft.original):
                draft.confirm_discard = True
            else:
                feedback.discard(scene, context.window_manager)
        elif action == "ADJUST":
            from mixar.modules.scribble_mark.core import feedback_context
            draft.adjust = []
            for item in draft.prior:
                obj = scene.objects.get(item['name'])
                if obj and obj.session_uid == item['uid']:
                    draft.adjust.append(feedback_context.describe(obj))
            draft.before = False
            if not draft.adjust:
                self.report({'INFO'}, "Point again to confirm the changed target")
        elif action == "RESET":
            draft.adjust = []
        elif action == "RETARGET" and draft.active:
            draft.retarget = True
        elif action == "COMPARE":
            draft.before = bool(draft.previous and not draft.before)
        elif action == "SELECT" and 0 <= self.index < len(draft.text):
            draft.select(scene, self.index)
            draft.images.recall(context, draft, self.index)
        elif action == "UNDO":
            if draft.writing:
                if draft.writing_strokes:
                    draft.writing_strokes.pop()
                overlay.set_live_strokes(draft.writing_strokes)
            else:
                draft.undo(context)
        elif action == "WRITE":
            if draft.writing:
                _convert(scene, draft)
            else:
                draft.saved = False
                draft.writing = True
        elif action == "CANCEL_INK":
            draft.writing = False
            draft.writing_strokes = []
            overlay.set_live_strokes([])
        elif action in {"point", "move", "outline", "keep"}:
            draft.saved = False
            draft.mode = action
        feedback.redraw(context, draft)
        return {'FINISHED'}


classes = (MIXAR_OT_viewport_feedback, MIXAR_OT_feedback_action)
