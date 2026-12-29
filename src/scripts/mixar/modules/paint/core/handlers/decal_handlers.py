# SPDX-FileCopyrightText: 2024 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Decal constraint update handler for Mixar paint system.

This module provides a depsgraph handler that applies shrinkwrap constraint
after transform operations on decal empty objects.
"""

import bpy
from bpy.app.handlers import persistent

from .....config.logging_config import get_logger

logger = get_logger(__name__)


def get_decal_shrinkwrap_constraint(decal_obj):
    """Get the shrinkwrap constraint on a decal object.

    Args:
        decal_obj: The decal empty object.

    Returns:
        bpy.types.Constraint: The shrinkwrap constraint, or None if not found.
    """
    if not decal_obj or not hasattr(decal_obj, 'constraints'):
        return None
    cs = [c for c in decal_obj.constraints if c.type == 'SHRINKWRAP']
    if len(cs) > 0:
        return cs[0]
    return None


@persistent
def mpaint_decal_constraint_update(scene, depsgraph):
    """Apply shrinkwrap constraint after transform operations.

    Only inspect transformed IDs from this dependency graph. Accessing
    ``context.selected_objects`` walks the whole view layer, even when a
    large ordinary modelling scene contains no decals at all.

    Args:
        scene: The current scene.
        depsgraph: The updated graph, including its own view layer.
    """
    try:
        wm = getattr(bpy.context, 'window_manager', None)
        if not wm or len(wm.operators) == 0:
            return
        op = wm.operators[-1]
        if not op.bl_idname.startswith('TRANSFORM_OT_'):
            return
        if not depsgraph.id_type_updated('OBJECT'):
            return

        op_id = op.bl_idname
        op_ptr = str(op.as_pointer())
        view_layer = depsgraph.view_layer

        for update in depsgraph.updates:
            if not update.is_updated_transform:
                continue
            updated_id = update.id
            if not isinstance(updated_id, bpy.types.Object):
                continue
            # Graph updates can expose evaluated IDs. Property writes belong
            # on the original object, and selection belongs to this graph's
            # view layer rather than whichever window currently has focus.
            obj = updated_id.original
            # Accessing a PointerProperty can materialize an IDProperty group.
            # Plain objects have no constraint to bake and need no paint state.
            if not obj.constraints:
                continue
            if not hasattr(obj, 'mp_decal') or not obj.mp_decal.enable_shrinkwrap:
                continue
            if not obj.select_get(view_layer=view_layer):
                continue

            # Keep the stamp on each object: a global operator cache could
            # swallow another decal's update during the same modal transform.
            if (obj.mp_decal.last_operator == op_id and
                    obj.mp_decal.last_operator_pointer == op_ptr):
                continue

            # Get shrinkwrap constraint
            c = get_decal_shrinkwrap_constraint(obj)
            if not c or c.mute:
                continue

            obj.mp_decal.last_operator = op_id
            obj.mp_decal.last_operator_pointer = op_ptr

            # Bake the snapped position.
            mat = obj.matrix_world.copy()
            try:
                c.mute = True
                obj.matrix_world = mat
            except Exception as e:
                logger.warning("Failed to bake decal position: %s", e)
            finally:
                c.mute = False

    except Exception as e:
        # Silently ignore errors in handler to avoid spamming console
        pass


def register_decal_handlers():
    """Register decal-related handlers."""
    if mpaint_decal_constraint_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(mpaint_decal_constraint_update)


def unregister_decal_handlers():
    """Unregister decal-related handlers."""
    if mpaint_decal_constraint_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(mpaint_decal_constraint_update)
