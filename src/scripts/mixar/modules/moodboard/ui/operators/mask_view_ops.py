# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Switch a mask-tool result card between its three views.

A Magic Select / Box / Lasso result lands as its own card
(``core/mask_result_card.py``) showing the object cut out. The view button on
that card's action row (native, ``mixie_draw_moodboard_media_actions.cc``)
opens this menu: Cut-out, Mask (black and white) or Original + Overlay. The
choice swaps which of the card's three packed images it shows, so switching
is instant and undoable.
"""

import bpy
from bpy.props import EnumProperty, StringProperty
from bpy.types import Operator

from mixar.modules.common.i18n import n_

from ...core.canvas_context import redraw_moodboard_canvases

VIEW_ITEMS = (
    ('CUTOUT', n_("Cut-out"), n_("Only the masked object, on transparency"), 'IMAGE_RGB_ALPHA'),
    ('MASK', n_("Mask"), n_("The mask in black and white"), 'MOD_MASK'),
    ('OVERLAY', n_("Original + Overlay"), n_("The source image with the mask drawn over it"),
     'OVERLAY'),
)


def result_item(scene, media_id: str):
    """The mask result card addressed by its graph id, or None."""
    for item in getattr(scene, "mixie_moodboard_images", ()):
        if media_id and item.node_id == media_id and item.mask_view_mask is not None:
            return item
    return None


class MIXIE_OT_moodboard_mask_view_menu(Operator):
    """Show this result as the cut-out, the black-and-white mask, or the original with the mask over it"""

    bl_idname = "mixie.moodboard_mask_view_menu"
    bl_label = "Result View"
    bl_options = {'INTERNAL'}

    media_id: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        item = result_item(context.scene, self.media_id)
        if item is None:
            return {'CANCELLED'}
        media_id, current = self.media_id, item.mask_view_mode

        def draw(menu, _context):
            for mode, label, description, icon in VIEW_ITEMS:
                op = menu.layout.operator(
                    MIXIE_OT_moodboard_set_mask_view.bl_idname,
                    text=label,
                    icon='CHECKMARK' if mode == current else icon,
                )
                op.media_id = media_id
                op.mode = mode

        context.window_manager.popup_menu(draw, title=n_("Show"), icon='IMAGE_DATA')
        return {'FINISHED'}

    def execute(self, context):
        return self.invoke(context, None)


class MIXIE_OT_moodboard_set_mask_view(Operator):
    """Change what this mask result card shows"""

    bl_idname = "mixie.moodboard_set_mask_view"
    bl_label = "Set Result View"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    media_id: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    mode: EnumProperty(name="View", items=[v[:3] for v in VIEW_ITEMS], default='CUTOUT')

    @classmethod
    def description(cls, context, properties):
        return next((v[2] for v in VIEW_ITEMS if v[0] == properties.mode), cls.__doc__)

    def execute(self, context):
        item = result_item(context.scene, self.media_id)
        if item is None:
            return {'CANCELLED'}
        item.mask_view_mode = self.mode
        redraw_moodboard_canvases()
        return {'FINISHED'}


classes = (MIXIE_OT_moodboard_mask_view_menu, MIXIE_OT_moodboard_set_mask_view)
