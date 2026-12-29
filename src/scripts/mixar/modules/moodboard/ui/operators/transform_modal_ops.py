# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Moodboard Modal Transform Operators

Interactive modal operators for grab, rotate and scale of moodboard items.
"""

import math

import bpy
from bpy.types import Operator

from mixar.modules.common.i18n import rpt_
from ...core.canvas_context import find_moodboard_canvas_region
from ...core.selection_transform import SelectionTransform
from .transform_ops import (
    get_all_items_to_transform,
    tag_mixie_redraw,
)


# Everything a grab can move, by the kind recorded in `_initial_positions`.
# Nodes are in here because a duplicated node has to be placeable with the
# mouse exactly like a duplicated image -- and because pressing G with a node
# selected should do the obvious thing.
_GRAB_COLLECTIONS = {
    'IMAGE': "mixie_moodboard_images",
    'TEXTBOX': "mixie_moodboard_textboxes",
    'ACTION_NODE': "mixie_moodboard_action_nodes",
    'ASSET_NODE': "mixie_moodboard_asset_nodes",
    # A frame carries `position_x`/`position_y` like every other kind, which is
    # what lets one capture move it. Its MEMBERS travel with it because
    # `get_all_items_to_transform` expands a selected frame into them -- not
    # because the frame drags them, so the two never double-apply the delta.
    'FRAME': "mixie_moodboard_frames",
}


def _grab_item(scene, item_type, index):
    """Resolve one recorded (kind, index) back to its item, or None.

    The collection can shrink under a running modal (an undo, a delete from
    another window), so every lookup is bounds-checked rather than trusted.
    """
    collection = getattr(scene, _GRAB_COLLECTIONS.get(item_type, ""), None)
    if collection is None or index >= len(collection):
        return None
    return collection[index]


def _selected_graph_nodes(scene):
    """(kind, index, x, y) for each selected inference and 3D asset node.

    Frames ride along here: a selected frame moves as one object, and its
    members are added separately by `get_all_items_to_transform`.
    """
    from .transform_ops import get_selected_frame_ids

    frame_ids = get_selected_frame_ids(scene)
    recorded = []
    for item_type in ('ACTION_NODE', 'ASSET_NODE'):
        collection = getattr(scene, _GRAB_COLLECTIONS[item_type], ())
        for index, node in enumerate(collection):
            in_moved_frame = bool(frame_ids) and getattr(node, "frame_id", "") in frame_ids
            if node.selected or in_moved_frame:
                recorded.append(
                    (item_type, index, node.position_x, node.position_y)
                )
    for index, frame in enumerate(getattr(scene, _GRAB_COLLECTIONS['FRAME'], ())):
        if frame.selected:
            recorded.append(('FRAME', index, frame.position_x, frame.position_y))
    return recorded


class MIXIE_OT_moodboard_grab(Operator):
    """Move selected moodboard items interactively"""

    bl_idname = "mixie.moodboard_grab"
    bl_label = "Grab/Move"
    bl_description = (
        "Move selected images, text boxes and nodes (G). Hold Ctrl to snap"
    )
    bl_options = {'REGISTER', 'UNDO'}

    # Store initial View2D mouse position and item positions
    _initial_view_x: float = 0.0
    _initial_view_y: float = 0.0

    def _get_view_coords(self, context, event):
        """Convert screen coordinates to View2D coordinates."""
        region = context.region
        if region and hasattr(region, 'view2d'):
            return region.view2d.region_to_view(
                event.mouse_region_x, event.mouse_region_y
            )
        return event.mouse_region_x, event.mouse_region_y

    def _resolve_membership(self, context):
        """Re-resolve the frame of every item this grab actually moved.

        A frame that travelled is deliberately NOT a reason to re-resolve
        anything else: its own members moved with it and keep their
        membership, and items it passed over were never part of the gesture.
        """
        scene = context.scene
        moved = []
        for item_type, index, _x, _y in self._initial_positions:
            if item_type == 'FRAME':
                continue
            item = _grab_item(scene, item_type, index)
            if item is not None:
                moved.append(item)
        if not moved:
            return
        try:
            from mixar.modules.moodboard.core.frames import resolve_membership

            resolve_membership(scene, moved)
        except Exception:  # noqa: BLE001 — a modal must never die on this
            pass

    def modal(self, context, event):
        if event.type == 'MOUSEMOVE':
            # Get current mouse position in View2D coordinates
            view_x, view_y = self._get_view_coords(context, event)

            # Calculate delta in View2D space (1:1 with item positions)
            delta_x = view_x - self._initial_view_x
            delta_y = view_y - self._initial_view_y

            if event.ctrl and self._initial_positions:
                # Same rule as the C++ drags: snap the FIRST recorded item to
                # the grid and shift the rest by the same delta, so a mixed
                # selection of images, text boxes and nodes keeps its shape.
                from mixar.modules.moodboard.constants import GRAPH_SNAP_GRID

                _kind, _index, anchor_x, anchor_y = self._initial_positions[0]
                delta_x = (
                    round((anchor_x + delta_x) / GRAPH_SNAP_GRID) * GRAPH_SNAP_GRID
                    - anchor_x
                )
                delta_y = (
                    round((anchor_y + delta_y) / GRAPH_SNAP_GRID) * GRAPH_SNAP_GRID
                    - anchor_y
                )

            scene = context.scene

            # Update positions of all selected items (with bounds checking)
            for item_type, index, init_x, init_y in self._initial_positions:
                item = _grab_item(scene, item_type, index)
                if item is None:
                    continue
                item.position_x = init_x + delta_x
                item.position_y = init_y + delta_y

            tag_mixie_redraw(context)
            return {'RUNNING_MODAL'}

        elif event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            # Confirm the move, then re-resolve frame membership: dragging an
            # item INTO a frame is how it joins one. Only on confirm, and only
            # for the items that moved -- a frame sweeping over the board must
            # not adopt whatever it passed over (see `resolve_membership`).
            self._resolve_membership(context)
            count = len(self._initial_positions)
            self.report({'INFO'}, rpt_("Moved {count} item(s)").format(count=count))
            return {'FINISHED'}

        elif event.type in {'RIGHTMOUSE', 'ESC'} and event.value == 'PRESS':
            # Cancel - restore original positions
            scene = context.scene
            for item_type, index, init_x, init_y in self._initial_positions:
                item = _grab_item(scene, item_type, index)
                if item is None:
                    continue
                item.position_x = init_x
                item.position_y = init_y

            tag_mixie_redraw(context)
            self.report({'INFO'}, "Move cancelled")
            return {'CANCELLED'}

        return {'PASS_THROUGH'}

    def invoke(self, context, event):
        scene = context.scene

        # Store initial mouse position in View2D coordinates
        self._initial_view_x, self._initial_view_y = self._get_view_coords(context, event)

        # Get all items to transform (including groups)
        image_indices, textbox_indices = get_all_items_to_transform(scene)

        # Store initial positions of all items to be transformed
        self._initial_positions = []

        for i in image_indices:
            if i < len(scene.mixie_moodboard_images):
                img = scene.mixie_moodboard_images[i]
                self._initial_positions.append(
                    ('IMAGE', i, img.position_x, img.position_y)
                )

        for i in textbox_indices:
            if i < len(scene.mixie_moodboard_textboxes):
                tb = scene.mixie_moodboard_textboxes[i]
                self._initial_positions.append(
                    ('TEXTBOX', i, tb.position_x, tb.position_y)
                )

        self._initial_positions.extend(_selected_graph_nodes(scene))

        if not self._initial_positions:
            self.report({'WARNING'}, "No items selected to move")
            return {'CANCELLED'}

        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}


def _cancel_transform(context, event, selection):
    return (context.scene.session_uid != selection.scene_uid
            or event.type == 'WINDOW_DEACTIVATE'
            or (event.type in {'RIGHTMOUSE', 'ESC'} and event.value == 'PRESS'))


def _restore_transform(context, selection, apply, value):
    scene = next((s for s in bpy.data.scenes if s.session_uid == selection.scene_uid), None)
    if scene is not None:
        apply(scene, value)
        tag_mixie_redraw(context)


class MIXIE_OT_moodboard_rotate(Operator):
    """Rotate selected moodboard items interactively based on mouse movement"""

    bl_idname = "mixie.moodboard_rotate"
    bl_label = "Rotate"
    bl_description = "Rotate selected images and text boxes interactively (R)"
    bl_options = {'REGISTER', 'UNDO'}

    def _get_mouse_angle(self, event):
        """Use canvas coordinates on both sides of the subtraction."""
        region = self._canvas
        x, y = region.view2d.region_to_view(event.mouse_x - region.x, event.mouse_y - region.y)
        px, py = self._selection.pivot
        return math.degrees(math.atan2(y - py, x - px))

    def modal(self, context, event):
        if _cancel_transform(context, event, self._selection):
            self.cancel(context)
            self.report({'INFO'}, "Rotation cancelled")
            return {'CANCELLED'}
        if event.type == 'MOUSEMOVE':
            angle = self._get_mouse_angle(event)
            self._rotation += math.remainder(angle - self._previous, 360.0)
            self._previous = angle
            self._selection.rotate(context.scene, self._rotation)
            tag_mixie_redraw(context)
            return {'RUNNING_MODAL'}
        if event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            count = len(self._selection.items)
            self.report({'INFO'}, rpt_("Rotated {count} item(s)").format(count=count))
            return {'FINISHED'}
        return {'PASS_THROUGH'}

    def cancel(self, context):
        _restore_transform(context, self._selection, self._selection.rotate, 0)

    def invoke(self, context, event):
        self._canvas = find_moodboard_canvas_region(context)
        self._selection = SelectionTransform(context.scene, *get_all_items_to_transform(context.scene))
        if not self._canvas or not self._selection.items:
            self.report({'WARNING'}, "No items selected to rotate")
            return {'CANCELLED'}
        self._previous = self._get_mouse_angle(event)
        self._rotation = 0.0
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}


class MIXIE_OT_moodboard_scale(Operator):
    """Scale selected moodboard items interactively based on mouse movement"""

    bl_idname = "mixie.moodboard_scale"
    bl_label = "Scale"
    bl_description = "Scale selected images and text boxes interactively (S)"
    bl_options = {'REGISTER', 'UNDO'}

    SCALE_PIXELS_PER_UNIT = 100.0

    def modal(self, context, event):
        if _cancel_transform(context, event, self._selection):
            self.cancel(context)
            self.report({'INFO'}, "Scale cancelled")
            return {'CANCELLED'}
        if event.type == 'MOUSEMOVE':
            delta = (event.mouse_x - self._initial_mouse_x) / self.SCALE_PIXELS_PER_UNIT
            self._selection.scale(context.scene, max(0.1, min(10.0, 1.0 + delta)))
            tag_mixie_redraw(context)
            return {'RUNNING_MODAL'}
        if event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            count = len(self._selection.items)
            self.report({'INFO'}, rpt_("Scaled {count} item(s)").format(count=count))
            return {'FINISHED'}
        return {'PASS_THROUGH'}

    def cancel(self, context):
        _restore_transform(context, self._selection, self._selection.scale, 1)

    def invoke(self, context, event):
        self._selection = SelectionTransform(context.scene, *get_all_items_to_transform(context.scene))
        if not self._selection.items:
            self.report({'WARNING'}, "No items selected to scale")
            return {'CANCELLED'}
        self._initial_mouse_x = event.mouse_x
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}


classes = (
    MIXIE_OT_moodboard_grab,
    MIXIE_OT_moodboard_rotate,
    MIXIE_OT_moodboard_scale,
)
