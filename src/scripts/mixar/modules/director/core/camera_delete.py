# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Remove a camera from the scene together with the shots that direct it.

The "My Cameras" card lists the scene's cameras, so its delete affordance has
to mean what it says: the CAMERA goes, not just Director's record of it. A
delete that left the object behind would leave a row that reappears the moment
the card is redrawn.

Remove the scene's shot records before removing the object clears their
camera pointers. Let Blender release the object's data and action users:
another camera may still use the same lens animation or action slot.
"""

from __future__ import annotations

import bpy

from mixar.modules.common.i18n import rpt_
from .shot_api import active_shot, remove_shot
from .tracking import clear_tracking


def shots_directing(state, camera) -> list[int]:
    """Indices of every shot (any state, any take) directing *camera*."""
    if state is None or camera is None:
        return []
    return [index for index, shot in enumerate(state.shots) if shot.camera == camera]


def _next_scene_camera(scene, removed):
    """Another camera for `scene.camera`, or ``None`` when that was the last."""
    for obj in scene.objects:
        if obj != removed and getattr(obj, "type", None) == 'CAMERA':
            return obj
    return None


def delete_camera(scene, camera) -> int:
    """Delete *camera* and every shot directing it. Returns shots removed.

    The scene's active camera is re-pointed BEFORE the object goes, so the
    viewport never spends a redraw with `scene.camera` dangling. When the
    deleted camera was the last one, the scene simply has none — Director's
    empty state ("No cameras yet") is the honest answer, not a camera minted
    behind the user's back.
    """
    # Object removal unlinks globally. Refuse before touching takes or tracking
    # when another scene still uses the camera, including through a shared collection.
    if scene.objects.get(camera.name) != camera:
        raise ValueError(rpt_("That camera is no longer in the scene"))
    if camera.library is not None or any(
        other != scene and (other.camera == camera or other.objects.get(camera.name) == camera)
        for other in bpy.data.scenes
    ):
        raise ValueError(rpt_("Only cameras local to this scene can be deleted here"))
    # The tracking constraint owns an aim helper parented to the target; it
    # exists only to be aimed at, so it goes with the camera that aimed.
    clear_tracking(camera)

    state = getattr(scene, "mixar_director", None)
    doomed = shots_directing(state, camera)
    # Highest index first: `state.shots.remove(i)` shifts everything after i.
    for index in sorted(doomed, reverse=True):
        remove_shot(scene, index, release_animation=False)

    if scene.camera == camera:
        scene.camera = _next_scene_camera(scene, camera)

    bpy.data.objects.remove(camera, do_unlink=True)

    # The surviving shots decide the session's state; an index left past the
    # end of a shortened collection is what `active_shot` clamps.
    active_shot(scene)
    return len(doomed)
