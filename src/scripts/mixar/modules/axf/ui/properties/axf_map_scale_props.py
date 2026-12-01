# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Material.axf_map_scale: Material Properties > AxF > Map Placement > Map Scale."""

import bpy
from bpy.props import FloatProperty


def _on_scale(mat, _context):
    from mixar.modules.axf.core import map_scale

    map_scale.apply(mat)          # a few node values: cheap enough for a slider drag


def register():
    bpy.types.Material.axf_map_scale = FloatProperty(
        name="Map Scale",
        description=(
            "Size of the AxF material's flakes, clear coat and textures relative to the "
            "scan (1.0 = the measured real size; 2.0 = twice as large). Applies to every "
            "object using the material and to Bake to Standard Material"),
        default=1.0, min=0.01, max=100.0, soft_min=0.1, soft_max=10.0,
        step=10, precision=2, update=_on_scale)


def unregister():
    if hasattr(bpy.types.Material, "axf_map_scale"):
        del bpy.types.Material.axf_map_scale
