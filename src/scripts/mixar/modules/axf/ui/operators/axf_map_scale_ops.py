# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Reset an AxF material's Map Scale to the scan's real size."""

from bpy.types import Operator


class MIXIE_OT_axf_map_scale_reset(Operator):
    bl_idname = "mixie.axf_map_scale_reset"
    bl_label = "Reset to Scan Size"
    bl_description = "Set Map Scale back to 1.0: the flakes, clear coat and textures at the scan's measured size"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        mat = getattr(context, "material", None)
        return mat is not None and getattr(mat, "axf_map_scale", 1.0) != 1.0

    def execute(self, context):
        context.material.axf_map_scale = 1.0      # the property's update rewrites the nodes
        self.report({'INFO'}, "AxF maps at the scan's size")
        return {'FINISHED'}


classes = (MIXIE_OT_axf_map_scale_reset,)
