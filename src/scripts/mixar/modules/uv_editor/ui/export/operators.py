# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Mixar UV Export Operators

Operators for UV export operations in the Mixar UV Editor.
"""

import bpy
from bpy.types import Operator

from mixar.modules.uv_editor.common.uv_utils import (
    poll_mixar_uv_editable,
    with_uv_context,
    get_operator_properties,
)
from mixar.modules.common.analytics.export_events import (
    capture_export_initiated,
    watch_native_completion,
)


class MIXAR_OT_export_uv_layout(Operator):
    """Export UV layout using stored properties"""
    bl_idname = "mixar.export_uv_layout"
    bl_label = "Export UV Layout"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return poll_mixar_uv_editable(context)

    @with_uv_context
    def execute(self, context, area):
        # Get stored operator properties
        op_props = get_operator_properties(context, "uv.export_layout")

        # The stock add-on replaces size with the open image dimensions when
        # invoked from an Image Editor. Use the window context for the file
        # picker so the panel's explicit resolution survives without changing
        # the editor's pinned image, selection or UVs.
        with context.temp_override(area=None, region=None):
            bpy.ops.uv.export_layout(
                'INVOKE_DEFAULT',
                mode=op_props.mode,
                size=op_props.size,
                opacity=op_props.opacity,
                export_all=op_props.export_all,
                modified=op_props.modified,
                export_tiles=op_props.export_tiles,
            )
        # uv.export_layout runs behind its modal file browser: report the
        # start now and the completion when its registered call lands in
        # wm.operators (never a path or an image name).
        try:
            size = getattr(op_props, "size", ())
            capture_export_initiated(context, "UV_LAYOUT", via="uv_editor")
            watch_native_completion("UV_LAYOUT", "UV_OT_export_layout", via="uv_editor", extra={
                "mode": getattr(op_props, "mode", ""),
                "size_x": int(size[0]), "size_y": int(size[1]),
                "opacity": float(getattr(op_props, "opacity", 0.0)),
                "export_all": bool(getattr(op_props, "export_all", False)),
                "modified": bool(getattr(op_props, "modified", False)),
                "export_tiles": getattr(op_props, "export_tiles", ""),
            })
        except Exception:
            pass
        return {'FINISHED'}


classes = (
    MIXAR_OT_export_uv_layout,
)
