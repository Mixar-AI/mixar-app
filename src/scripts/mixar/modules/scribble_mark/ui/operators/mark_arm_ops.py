# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Route Escape from the separate Mixie window to viewport feedback."""
import bpy
from bpy.types import Operator

from mixar.modules.scribble_mark.core import scribble_mode


class MIXAR_OT_scribble_done(Operator):
    bl_idname = "mixar.scribble_done"
    bl_label = "Cancel feedback"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return scribble_mode.is_armed(context.window_manager)

    def invoke(self, context, event):
        return {'FINISHED'} if event.is_repeat else self.execute(context)

    def execute(self, context):
        return bpy.ops.mixar.feedback_action(action='ESCAPE')


classes = (MIXAR_OT_scribble_done,)
