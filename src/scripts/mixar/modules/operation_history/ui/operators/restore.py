# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Observe the first potential edit between a restore and the quiet timer.

A depsgraph notification already contains the edit. Take the before state
while dispatch can still pass the original input on to the editing operator.
"""

import bpy

from ...core import capture_service as capture


def before_edit(event):
    if event.value not in {'PRESS', 'DOUBLE_CLICK', 'CLICK_DRAG'}:
        return
    if event.type in {'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_SHIFT', 'RIGHT_SHIFT',
                      'LEFT_ALT', 'RIGHT_ALT', 'OSKEY'}:
        return
    if event.type == 'Z' and (event.ctrl or event.oskey) and not event.alt:
        return
    capture.refresh_restored()


class MIXAR_OT_history_before_edit(bpy.types.Operator):
    bl_idname = "mixar.history_before_edit"
    bl_label = ""
    bl_options = {'INTERNAL'}

    _timer = None

    def invoke(self, context, event):
        if not capture.restore_pending():
            return {'CANCELLED'}
        wm = context.window_manager
        # Wake even an idle window so its observer retires after the quiet timer.
        self._timer = wm.event_timer_add(capture._MIN_TICK_SECONDS, window=context.window)
        if not wm.modal_handler_add(self):
            self.cancel(context)
            return {'CANCELLED'}
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if capture.restore_pending():
            before_edit(event)
        if capture.restore_pending():
            return {'PASS_THROUGH'}
        self.cancel(context)
        return {'CANCELLED', 'PASS_THROUGH'}

    def cancel(self, context):
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None


classes = (MIXAR_OT_history_before_edit,)
