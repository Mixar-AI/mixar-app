# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Mixar UV Projection Operators

Operators for UV projection in the Mixar UV Editor.
"""

import bpy
import bmesh
import mathutils
from bpy.types import Operator
from bpy.props import EnumProperty, FloatProperty, BoolProperty

from mixar.modules.common.i18n import rpt_
from mixar.modules.uv_editor.common.uv_utils import (
    get_mixar_uv_image_editor,
    poll_mixar_uv_edit_mode,
    with_uv_context,
    get_operator_properties,
)


# =============================================================================
# Blender Built-in Projection Wrappers
# =============================================================================

class MIXAR_OT_cube_project(Operator):
    """Project UVs using cube projection"""
    bl_idname = "mixar.cube_project"
    bl_label = "Cube Projection"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return poll_mixar_uv_edit_mode(context)

    @with_uv_context
    def execute(self, context, area):
        op_props = get_operator_properties(context, "uv.cube_project")
        with context.temp_override(area=area):
            bpy.ops.uv.cube_project(
                cube_size=op_props.cube_size,
                correct_aspect=op_props.correct_aspect,
                clip_to_bounds=op_props.clip_to_bounds,
                scale_to_bounds=op_props.scale_to_bounds
            )
        return {'FINISHED'}


class MIXAR_OT_cylinder_project(Operator):
    """Project UVs using cylinder projection"""
    bl_idname = "mixar.cylinder_project"
    bl_label = "Cylinder Projection"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return poll_mixar_uv_edit_mode(context)

    @with_uv_context
    def execute(self, context, area):
        op_props = get_operator_properties(context, "uv.cylinder_project")
        with context.temp_override(area=area):
            bpy.ops.uv.cylinder_project(
                direction=op_props.direction,
                align=op_props.align,
                pole=op_props.pole,
                seam=op_props.seam,
                radius=op_props.radius,
                correct_aspect=op_props.correct_aspect,
                clip_to_bounds=op_props.clip_to_bounds,
                scale_to_bounds=op_props.scale_to_bounds
            )
        return {'FINISHED'}


class MIXAR_OT_sphere_project(Operator):
    """Project UVs using sphere projection"""
    bl_idname = "mixar.sphere_project"
    bl_label = "Sphere Projection"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return poll_mixar_uv_edit_mode(context)

    @with_uv_context
    def execute(self, context, area):
        op_props = get_operator_properties(context, "uv.sphere_project")
        with context.temp_override(area=area):
            bpy.ops.uv.sphere_project(
                direction=op_props.direction,
                align=op_props.align,
                pole=op_props.pole,
                seam=op_props.seam,
                correct_aspect=op_props.correct_aspect,
                clip_to_bounds=op_props.clip_to_bounds,
                scale_to_bounds=op_props.scale_to_bounds
            )
        return {'FINISHED'}


class MIXAR_OT_reset_uvs(Operator):
    """Reset UVs to default 0-1 space"""
    bl_idname = "mixar.reset_uvs"
    bl_label = "Reset UVs"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return poll_mixar_uv_edit_mode(context)

    @with_uv_context
    def execute(self, context, area):
        with context.temp_override(area=area):
            bpy.ops.uv.reset()
        return {'FINISHED'}


# =============================================================================
# Custom Projection Operators (Maya-style)
# =============================================================================

def _aspect(context, correct):
    """Read the editor and image size once per projection."""
    if correct:
        area = get_mixar_uv_image_editor(context)
        image = area.spaces.active.image if area else None
        if image:
            width, height = image.size
            if width > 0 and height > 0:
                return width / height
    return 1.0


def _dominant_axis(normal):
    x, y, z = map(abs, normal)
    if z >= x and z >= y:
        return 2
    return 1 if y >= x else 0


# World-coordinate components to project for each dominant normal axis.
_PLANE = ((1, 2), (0, 2), (0, 1))


class MIXAR_OT_camera_project(Operator):
    """Project UVs from the current camera view (similar to Maya Camera Based projection)"""
    bl_idname = "mixar.camera_project"
    bl_label = "Camera Based Projection"
    bl_options = {'REGISTER', 'UNDO'}

    scale: FloatProperty(
        name="Scale",
        description="Scale factor for UV projection",
        default=1.0,
        min=0.001,
        max=100.0
    )

    correct_aspect: BoolProperty(
        name="Correct Aspect",
        description="Map UVs taking image aspect ratio into account",
        default=True
    )

    @classmethod
    def poll(cls, context):
        if not poll_mixar_uv_edit_mode(context):
            return False
        # Need a 3D view with a camera or perspective view
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                return True
        return False

    def execute(self, context):
        obj = context.active_object
        if not obj or obj.type != 'MESH':
            self.report({'ERROR'}, "No active mesh object")
            return {'CANCELLED'}

        region = next((a.spaces.active.region_3d for a in context.screen.areas
                       if a.type == 'VIEW_3D' and a.spaces.active.region_3d), None)
        if not region:
            self.report({'ERROR'}, "No 3D view found")
            return {'CANCELLED'}

        view = region.view_matrix @ obj.matrix_world
        scale = self.scale
        scale_v = scale * _aspect(context, self.correct_aspect)
        bm = bmesh.from_edit_mesh(obj.data)
        uv_layer = bm.loops.layers.uv.verify()
        for face in bm.faces:
            if face.select:
                for loop in face.loops:
                    co = view @ loop.vert.co
                    loop[uv_layer].uv = (co.x * scale + 0.5, co.y * scale_v + 0.5)

        bmesh.update_edit_mesh(obj.data)
        return {'FINISHED'}


class MIXAR_OT_normal_project(Operator):
    """Project UVs based on face normals (similar to Maya Automatic Mapping)"""
    bl_idname = "mixar.normal_project"
    bl_label = "Normal Projection"
    bl_options = {'REGISTER', 'UNDO'}

    scale: FloatProperty(
        name="Scale",
        description="Scale factor for UV projection",
        default=1.0,
        min=0.001,
        max=100.0
    )

    correct_aspect: BoolProperty(
        name="Correct Aspect",
        description="Map UVs taking image aspect ratio into account",
        default=True
    )

    @classmethod
    def poll(cls, context):
        return poll_mixar_uv_edit_mode(context)

    def execute(self, context):
        obj = context.active_object
        if not obj or obj.type != 'MESH':
            self.report({'ERROR'}, "No active mesh object")
            return {'CANCELLED'}

        obj_matrix = obj.matrix_world
        normals = obj_matrix.to_3x3().inverted_safe().transposed()
        scale = self.scale
        scale_v = scale * _aspect(context, self.correct_aspect)
        bm = bmesh.from_edit_mesh(obj.data)
        uv_layer = bm.loops.layers.uv.verify()

        for face in bm.faces:
            if not face.select:
                continue
            normal = normals @ face.normal
            axis = _dominant_axis(normal)
            u, v = _PLANE[axis]
            scale_u = -scale if normal[axis] < 0 else scale
            for loop in face.loops:
                co = obj_matrix @ loop.vert.co
                loop[uv_layer].uv = (co[u] * scale_u, co[v] * scale_v)

        bmesh.update_edit_mesh(obj.data)
        return {'FINISHED'}


class MIXAR_OT_planar_project(Operator):
    """Project UVs from a planar projection (similar to Maya Planar Mapping)"""
    bl_idname = "mixar.planar_project"
    bl_label = "Planar Projection"
    bl_options = {'REGISTER', 'UNDO'}

    axis: EnumProperty(
        name="Axis",
        description="Projection axis",
        items=[
            ('X', "X", "Project along X axis (YZ plane)"),
            ('Y', "Y", "Project along Y axis (XZ plane)"),
            ('Z', "Z", "Project along Z axis (XY plane)"),
            ('BEST', "Best Planar", "Automatically choose best axis based on selection"),
        ],
        default='BEST'
    )

    scale: FloatProperty(
        name="Scale",
        description="Scale factor for UV projection",
        default=1.0,
        min=0.001,
        max=100.0
    )

    correct_aspect: BoolProperty(
        name="Correct Aspect",
        description="Map UVs taking image aspect ratio into account",
        default=True
    )

    center_uvs: BoolProperty(
        name="Center UVs",
        description="Center the projected UVs in UV space",
        default=True
    )

    @classmethod
    def poll(cls, context):
        return poll_mixar_uv_edit_mode(context)

    def execute(self, context):
        obj = context.active_object
        if not obj or obj.type != 'MESH':
            self.report({'ERROR'}, "No active mesh object")
            return {'CANCELLED'}

        obj_matrix = obj.matrix_world

        bm = bmesh.from_edit_mesh(obj.data)
        uv_layer = bm.loops.layers.uv.verify()

        # Collect all selected faces
        selected_faces = [f for f in bm.faces if f.select]
        if not selected_faces:
            self.report({'WARNING'}, "No faces selected")
            return {'CANCELLED'}

        if self.axis == 'BEST':
            normals = obj_matrix.to_3x3().inverted_safe().transposed()
            average = mathutils.Vector((0, 0, 0))
            for face in selected_faces:
                average += (normals @ face.normal).normalized()
            axis = _dominant_axis(average)
        else:
            axis = 'XYZ'.index(self.axis)
        i, j = _PLANE[axis]
        scale = self.scale
        scale_v = scale * _aspect(context, self.correct_aspect)
        center = self.center_uvs
        pending = []
        for face in selected_faces:
            for loop in face.loops:
                co = obj_matrix @ loop.vert.co
                u, v = co[i] * scale, co[j] * scale_v
                if center:
                    pending.append((loop, u, v))
                else:
                    loop[uv_layer].uv = (u, v)

        if pending:
            offset_u = 0.5 - (min(p[1] for p in pending) + max(p[1] for p in pending)) / 2
            offset_v = 0.5 - (min(p[2] for p in pending) + max(p[2] for p in pending)) / 2
            for loop, u, v in pending:
                loop[uv_layer].uv = (u + offset_u, v + offset_v)

        bmesh.update_edit_mesh(obj.data)
        return {'FINISHED'}


# =============================================================================
# Unified Project dispatcher
# =============================================================================

_PROJECTION_OPERATOR = {
    'CUBE': "mixar.cube_project",
    'CYLINDER': "mixar.cylinder_project",
    'SPHERE': "mixar.sphere_project",
    'CAMERA': "mixar.camera_project",
    'NORMAL': "mixar.normal_project",
    'PLANAR': "mixar.planar_project",
}


class MIXAR_OT_project(Operator):
    """Project UVs using the type and properties shown in the Projection panel"""
    bl_idname = "mixar.project"
    bl_label = "Project"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return poll_mixar_uv_edit_mode(context)

    def execute(self, context):
        wm = context.window_manager
        ui = getattr(wm, 'mixar_uv_ui', None)
        if ui is None:
            self.report({'ERROR'}, "Mixar UV UI state not initialized")
            return {'CANCELLED'}

        op_idname = _PROJECTION_OPERATOR.get(ui.projection_type)
        if op_idname is None:
            self.report({'ERROR'}, rpt_("Unknown projection type: {type}").format(
                type=ui.projection_type))
            return {'CANCELLED'}

        # A nested EXEC_DEFAULT does not inherit operator_properties_last.
        # Forward exactly the fields drawn by the custom projection panels.
        settings = {}
        if ui.projection_type in {'CAMERA', 'NORMAL', 'PLANAR'}:
            props = get_operator_properties(context, op_idname)
            if props is None:
                return {'CANCELLED'}
            settings.update(scale=props.scale, correct_aspect=props.correct_aspect)
            if ui.projection_type == 'PLANAR':
                settings.update(axis=props.axis, center_uvs=props.center_uvs)
        module_name, op_name = op_idname.split('.', 1)
        op = getattr(getattr(bpy.ops, module_name), op_name)
        return op('EXEC_DEFAULT', **settings)


classes = (
    MIXAR_OT_cube_project,
    MIXAR_OT_cylinder_project,
    MIXAR_OT_sphere_project,
    MIXAR_OT_reset_uvs,
    MIXAR_OT_camera_project,
    MIXAR_OT_normal_project,
    MIXAR_OT_planar_project,
    MIXAR_OT_project,
)
