# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Focused operators for the camera-gate controls in Director."""

from bpy.props import EnumProperty, IntProperty
from bpy.types import Operator

from ...constants import LENS_TYPE_ITEMS
from ...core.panoramic import show_panoramic_lens
from ...core.shot_api import active_shot, refresh_manifest


def _editable_camera(context):
    state = getattr(context.scene, "mixar_director", None)
    shot = active_shot(context.scene) if state else None
    if (
        state is None
        or not state.is_directing
        or shot is None
        or shot.state != 'DRAFT'
        or shot.camera is None
        or shot.camera.type != 'CAMERA'
    ):
        return None, None
    return shot, shot.camera


def _editable_shot(context):
    shot = active_shot(context.scene)
    if shot is None or shot.state != 'DRAFT' or shot.camera is None:
        return None
    return shot


class MIXAR_OT_director_set_lens(Operator):
    """Apply a familiar focal-length preset to the active shot camera"""

    bl_idname = "mixar.director_set_lens"
    bl_label = "Set Lens"
    bl_options = {'REGISTER', 'UNDO'}

    lens_mm: IntProperty(name="Lens", default=35, min=1, max=500)

    def execute(self, context):
        shot = _editable_shot(context)
        if shot is None:
            return {'CANCELLED'}
        shot.camera.data.lens = self.lens_mm
        if shot.beats:
            refresh_manifest(context.scene, shot)
        return {'FINISHED'}


class MIXAR_OT_director_set_lens_type(Operator):
    """Switch the shot camera between lens projection types"""

    bl_idname = "mixar.director_set_lens_type"
    bl_label = "Set Lens Type"
    bl_options = {'REGISTER', 'UNDO'}

    lens_type: EnumProperty(
        name="Lens Type",
        items=LENS_TYPE_ITEMS,
        default="PERSP",
    )

    def execute(self, context):
        shot, camera = _editable_camera(context)
        if shot is None or camera is None:
            return {'CANCELLED'}
        camera.data.type = self.lens_type
        if self.lens_type == 'PANO':
            # Only Cycles draws a panoramic camera; see `core/panoramic.py`.
            for problem in show_panoramic_lens(context):
                self.report({'WARNING'}, problem)
        if shot.beats:
            refresh_manifest(context.scene, shot)
        if context.area is not None:
            context.area.tag_redraw()
        return {'FINISHED'}


classes = (
    MIXAR_OT_director_set_lens,
    MIXAR_OT_director_set_lens_type,
)
