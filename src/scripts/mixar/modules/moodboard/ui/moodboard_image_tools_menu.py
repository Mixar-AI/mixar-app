# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Image Tools submenu on a selected still: the catalog's image tasks.

Every row is gated on a catalog model publishing its task, so a backend
without such a model shows nothing and a new one lights up without a client
release. Groups: cut-outs, layers, upscaling, maps, vector, mask edit.
"""

from bpy.types import Menu

from mixar.modules.common.i18n import iface_

from ..core.image_tasks import ACTIONS
from .operators.image_svg_ops import selected_svg_image
from .operators.image_task_ops import active_mask_image, available_task_models, selected_still

_GROUPS = (
    ("REMOVE_BACKGROUND", "CUT_OUT"),
    ("LAYERS",),
    ("UPSCALE_2K", "UPSCALE_4K", "UPSCALE_8K"),
    ("DEPTH", "NORMALS"),
    ("VECTORIZE",),
    ("EDIT_MASK",),
)


def offered_actions():
    """Action keys whose task a catalog model offers, in menu order."""
    tasks = available_task_models()
    return [key for group in _GROUPS for key in group if ACTIONS[key].task in tasks]


class MIXIE_MT_moodboard_image_tools(Menu):
    bl_idname = "MIXIE_MT_moodboard_image_tools"
    bl_label = "Image Tools"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = 'INVOKE_DEFAULT'
        offered = set(offered_actions())
        item = selected_still(context.scene)
        has_mask = item is not None and active_mask_image(item) is not None
        drew = False
        for group in _GROUPS:
            keys = [key for key in group if key in offered]
            if not keys:
                continue
            if drew:
                layout.separator()
            for key in keys:
                action = ACTIONS[key]
                row = layout.row()
                if action.needs_mask:
                    row.enabled = has_mask
                op = row.operator(
                    "mixie.moodboard_image_task", text=iface_(action.label), icon=action.icon,
                )
                op.action = key
                op.prompt = ""
            drew = True
        if selected_svg_image(context.scene) is not None:
            layout.separator()
            layout.operator("mixie.moodboard_save_svg", icon='EXPORT')
        if not drew:
            layout.label(text="No image tools are available right now")


def draw_image_tools_entry(layout) -> None:
    """The context-menu entry, shown only when some tool is offered."""
    if offered_actions():
        layout.menu("MIXIE_MT_moodboard_image_tools", icon='IMAGE_DATA')


classes = (MIXIE_MT_moodboard_image_tools,)
