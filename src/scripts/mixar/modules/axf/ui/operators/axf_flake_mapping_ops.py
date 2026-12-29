# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Place an AxF material's maps (car paint flakes and clear coat, SVBRDF texture) along a
real-size UV map or by box projection."""

import bpy
from bpy.props import EnumProperty, StringProperty
from bpy.types import Operator


class MIXIE_OT_axf_flake_mapping(Operator):
    bl_idname = "mixie.axf_flake_mapping"
    bl_label = "AxF Map Placement"
    bl_description = (
        "Place the AxF material's flakes, clear coat or texture along each object's UV map, "
        "rescaled per UV island to the scan's real size (follows curved parts, seams only "
        "where the UV map is cut), or back on the box projection used at import. Every mesh "
        "using the material gets its own real-size UV map"
    )
    bl_options = {'REGISTER', 'UNDO'}

    mapping: EnumProperty(
        name="Mapping",
        items=(
            ('UV', "UV Map", "Along each object's UV map, rescaled per island to the scan's real size"),
            ('BOX', "Box Projection", "Projected from the dominant axis of the object's surface"),
        ),
        default='UV',
    )
    uv_map: StringProperty(
        name="UV Map",
        description="Source UV map (empty: each object's active render UV map)",
        default="",
    )

    @classmethod
    def poll(cls, context):
        from mixar.modules.axf.core import flake_mapping

        obj = context.active_object
        mat = getattr(context, "material", None) or (obj.active_material if obj else None)
        if not flake_mapping.has_mapping(mat):
            cls.poll_message_set("The active material is not an AxF material with mapped textures")
            return False
        return True

    def execute(self, context):
        from mixar.modules.axf.core import flake_mapping, real_size_uv
        from mixar.modules.common.i18n import rpt_

        obj = context.active_object
        mat = getattr(context, "material", None) or (obj.active_material if obj else None)
        if self.mapping == 'BOX':
            from mixar.modules.axf.core.box_projection import object_scale_group

            object_scale_group()
            flake_mapping.set_mapping(mat, flake_mapping.MAPPING_BOX)
            self.report({'INFO'}, "AxF maps placed by box projection")
            return {'FINISHED'}

        meshes = real_size_uv.meshes_using(mat, context.scene.objects)
        if not meshes:
            self.report({'ERROR'}, "No mesh in the scene uses this material")
            return {'CANCELLED'}
        results = real_size_uv.apply(mat, meshes, self.uv_map)
        along = sum(r["source"] == real_size_uv.SOURCE_UV for _, r in results)
        self.report({'INFO'}, rpt_("AxF maps at real size on {n} objects: {uv} along their UV maps, "
                                   "{box} by box projection (no UV map or a stretched one)")
                    .format(n=len(results), uv=along, box=len(results) - along))
        return {'FINISHED'}


classes = (MIXIE_OT_axf_flake_mapping,)
