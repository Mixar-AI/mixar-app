# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Context-safe native 3D viewport and camera-session helpers."""

from __future__ import annotations

import bpy

from mixar.modules.common.i18n import data_, rpt_
from ..constants import DIRECTOR_CAMERA_BASENAME
from .frame_math import write_preview_range
from .selection_state import restore_selection, selection_names


_VIEW_STATES: dict[int, dict] = {}


def _scene_key(scene) -> int:
    try:
        return int(scene.as_pointer())
    except Exception:
        return id(scene)


def _live_id(reference):
    """Return *reference* only while its underlying ID is still alive.

    ``_VIEW_STATES`` keeps Python ID references for an entire directing
    session. Deleting the datablock meanwhile (outliner delete, undo
    swapping Main) frees the StructRNA underneath, after which any attribute
    access raises ``ReferenceError: StructRNA ... has been removed``.
    """
    if reference is None:
        return None
    try:
        reference.name
    except ReferenceError:
        return None
    return reference


def find_view3d_context(context):
    """Return ``(window, area, window_region, space)`` for a 3D viewport."""
    current_area = getattr(context, "area", None)
    current_window = getattr(context, "window", None)
    # Fullscreen replaces ScrAreas. Only read areas enumerated from live
    # window screens, never a potentially freed context.area wrapper.
    best = None
    best_size = -1
    for window in getattr(context.window_manager, "windows", ()):
        screen = getattr(window, "screen", None)
        for area in getattr(screen, "areas", ()):
            if area.type != 'VIEW_3D':
                continue
            region = next(
                (item for item in area.regions if item.type == 'WINDOW'),
                None,
            )
            if region is not None and window == current_window and area == current_area:
                return window, area, region, area.spaces.active
            if current_window is not None and window != current_window:
                continue
            size = area.width * area.height
            if region is not None and size > best_size:
                best = (window, area, region, area.spaces.active)
                best_size = size
    return best


def create_camera_from_view(context):
    """Create a native camera aligned to the current viewport."""
    target = find_view3d_context(context)
    if target is None:
        raise RuntimeError(rpt_("No 3D viewport is available"))
    _window, _area, _region, space = target
    camera_data = bpy.data.cameras.new(data_(DIRECTOR_CAMERA_BASENAME))
    camera = bpy.data.objects.new(data_(DIRECTOR_CAMERA_BASENAME), camera_data)
    context.scene.collection.objects.link(camera)
    camera.matrix_world = space.region_3d.view_matrix.inverted()
    camera.data.show_passepartout = True
    camera.data.passepartout_alpha = 0.8
    camera.data.show_composition_thirds = True
    return camera


def remember_view(context, scene) -> None:
    target = find_view3d_context(context)
    if target is None or _scene_key(scene) in _VIEW_STATES:
        return
    _window, _area, _region, space = target
    region_3d = space.region_3d
    local_camera = getattr(space, "camera", None)
    _VIEW_STATES[_scene_key(scene)] = {
        "view_perspective": region_3d.view_perspective,
        "view_location": region_3d.view_location.copy(),
        "view_rotation": region_3d.view_rotation.copy(),
        "view_distance": region_3d.view_distance,
        "camera_framing": {
            name: tuple(value) if name == "view_camera_offset" else value
            for name in ("view_camera_offset", "view_camera_zoom")
            if (value := getattr(region_3d, name, None)) is not None
        },
        "gizmos": {
            name: getattr(space, name)
            for name in ("show_gizmo", "show_gizmo_object_translate", "show_gizmo_object_rotate")
            if hasattr(space, name)
        },
        "selection": selection_names(context),
        "lock_camera": space.lock_camera,
        "local_camera": local_camera,
        # Undo can free-and-recreate the object; the name recovers it then.
        "local_camera_name": getattr(local_camera, "name", ""),
        "chrome": {
            name: getattr(space, name)
            for name in (
                "show_region_ui",
                "show_region_toolbar",
                "show_region_hud",
            )
            if hasattr(space, name)
        },
        # Overlay text ("Camera Perspective", the collection path) is the one
        # stock overlay the designed surface has no place for.
        "overlay": {
            name: getattr(space.overlay, name)
            for name in ("show_text",)
            if hasattr(getattr(space, "overlay", None), name)
        },
        # Directing scopes the PREVIEW RANGE to the active shot's beats
        # (`release_preview_range`), which is a scene setting the user may have
        # been using themselves. Without this the session leaves their scene
        # with a preview range they never set, and playback silently confined
        # to the last shot they looked at.
        "preview_range": {
            name: getattr(scene, name)
            for name in ("use_preview_range", "frame_preview_start", "frame_preview_end")
            if hasattr(scene, name)
        },
    }


def enter_director_surface(context):
    """Enter the calm viewport shell used by the native Director UI."""
    target = find_view3d_context(context)
    if target is None:
        raise RuntimeError(rpt_("No 3D viewport is available"))
    _window, area, _region, space = target
    remember_view(context, context.scene)
    # Only toggle a region that is actually open: setting show_region_* to a
    # value it already holds still re-runs Blender's show/hide animation, which
    # is the N-panel flash seen when entering or leaving Director.
    for name in ("show_region_ui", "show_region_toolbar", "show_region_hud"):
        if hasattr(space, name) and getattr(space, name):
            setattr(space, name, False)
    overlay = getattr(space, "overlay", None)
    if overlay is not None and getattr(overlay, "show_text", False):
        overlay.show_text = False
    area.tag_redraw()
    return target


# The viewport grid is one thing to a director: the persp/User floor plane,
# the fixed-plane ortho grid, and the X/Y axis lines. The floor flag is the
# truth the chip reads (and what the C++ strip paints from, via
# View3D.gridflag & V3D_SHOW_FLOOR); the ortho flag (V3D_SHOW_ORTHO_GRID) is
# the separate plane the overlay's fixed-plane branch draws in Top/Right/Front
# views, so toggling without it leaves the grid on screen there.
_GRID_FLAGS = ("show_floor", "show_axis_x", "show_axis_y", "show_ortho_grid")


def grid_shown(space) -> bool:
    """Whether the viewport's grid lines are visible."""
    overlay = getattr(space, "overlay", None)
    return bool(getattr(overlay, "show_floor", False))


def toggle_grid(space) -> bool:
    """Flip the floor grid and both axis lines together; return the new state."""
    overlay = getattr(space, "overlay", None)
    if overlay is None:
        return False
    shown = not grid_shown(space)
    for name in _GRID_FLAGS:
        if hasattr(overlay, name):
            setattr(overlay, name, shown)
    return shown


def enter_camera_view(context, camera, *, remember: bool = True):
    """Make *camera* the scene camera and enter lock-to-camera view."""
    target = find_view3d_context(context)
    if target is None:
        raise RuntimeError(rpt_("No 3D viewport is available"))
    _window, area, _region, space = target
    if remember:
        remember_view(context, context.scene)
    context.scene.camera = camera
    if hasattr(space, "camera"):
        space.camera = camera
    # PERSPECTIVE first, then the camera. Blender remembers the projection a
    # camera view was entered FROM and returns to it when the view is orbited
    # back out, so entering straight from the aerial view's ORTHO left every
    # later pan and orbit orthographic — the scene flattened out and nothing
    # in Cinema Mode said why. The camera's own projection is unaffected: this
    # is the VIEW, not `camera.data.type`.
    if space.region_3d.view_perspective != 'PERSP':
        space.region_3d.view_perspective = 'PERSP'
    space.region_3d.view_perspective = 'CAMERA'
    # "Lock Camera to View" ON, for the whole session. In Cinema Mode the
    # camera IS what the director is moving, so a viewport orbit, pan or
    # dolly inside the frame has to move it — that is the mode, not a side
    # effect. (It is also what lets walk drive the camera; `invoke_walk` no
    # longer has to turn it on for itself.) The wheel aimed at a Cinema card
    # is handled where it belongs, by `mixar.director_scroll_cameras`
    # absorbing it over the columns, rather than by taking the lock away.
    space.lock_camera = True
    # Camera view, free-fly exploration and the aerial view are mutually
    # exclusive; every path back into a camera (shot switch, keyframe jump,
    # new take, Back to Shot) must end Explore — or the overlay keeps
    # offering Add Camera Here in-frame — and Aerial, or the stage keeps
    # placing the camera on click.
    state = getattr(context.scene, "mixar_director", None)
    if state is not None and state.navigation_mode in {'EXPLORE', 'AERIAL'}:
        state.navigation_mode = 'NAVIGATE'
    area.tag_redraw()
    return target


def enter_free_view(context):
    """Leave camera lock so navigation moves the viewpoint, not the camera."""
    target = find_view3d_context(context)
    if target is None:
        raise RuntimeError(rpt_("No 3D viewport is available"))
    _window, area, _region, space = target
    space.lock_camera = False
    # Any projection that is not perspective, not just the camera's. Guarding
    # on CAMERA alone left the aerial view's ORTHO in place on the way out of
    # it, which is a free view that cannot show depth.
    if space.region_3d.view_perspective != 'PERSP':
        space.region_3d.view_perspective = 'PERSP'
    area.tag_redraw()
    return target


def enter_aerial_view(context, scene):
    """Look straight down on the whole scene in an ORTHO top view.

    The viewport that existed before the session is remembered first (a
    no-op when the session already did), so Finish restores it as usual.
    The view fits the scene's padded XY bounds — the same rule the aerial
    map card uses (``core/scene_bounds.py``) — with the shot camera included.
    """
    from mathutils import Quaternion

    from . import scene_bounds
    from .shot_api import active_shot

    target = find_view3d_context(context)
    if target is None:
        raise RuntimeError(rpt_("No 3D viewport is available"))
    _window, area, region, space = target
    remember_view(context, scene)

    bounds = scene_bounds.world_bounds(scene_bounds.scene_bound_items(scene))
    shot = active_shot(scene)
    camera = getattr(shot, "camera", None) if shot is not None else None
    camera_xy = None
    if camera is not None:
        camera_xy = (camera.matrix_world.translation.x, camera.matrix_world.translation.y)
    rect = scene_bounds.padded_xy(bounds, camera_xy)
    z_mid = (bounds[0][2] + bounds[1][2]) * 0.5 if bounds is not None else 0.0
    location, distance = scene_bounds.aerial_view(
        rect, z_mid, region.width, region.height, getattr(space, "lens", 50.0)
    )

    region_3d = space.region_3d
    space.lock_camera = False
    region_3d.view_perspective = 'ORTHO'
    region_3d.view_rotation = Quaternion((1.0, 0.0, 0.0, 0.0))
    region_3d.view_location = location
    region_3d.view_distance = distance
    state = getattr(scene, "mixar_director", None)
    if state is not None:
        state.navigation_mode = 'AERIAL'
    area.tag_redraw()
    return target


def invoke_explore_walk(context):
    """Fly the viewport with WASD walk while no camera is being driven.

    Generated worlds import at a scale where orbit/zoom alone cannot reach
    an interior vantage point comfortably; walk is the travel tool. The
    shot camera stays untouched — Add Camera Here captures the view later.

    BLENDER'S walk, not the Cinema one: Explore flies the VIEWPORT, and the
    Cinema walk drives the shot camera through the world matrix. They are
    different subjects, and free-flying a viewport is exactly what
    `view3d.walk` is for.
    """
    target = enter_free_view(context)
    window, area, region, space = target
    with context.temp_override(
        window=window,
        area=area,
        region=region,
        space_data=space,
    ):
        return bpy.ops.view3d.walk('INVOKE_DEFAULT'), target


def restore_view(context, scene) -> None:
    """Restore the viewport that existed before the directing session."""
    state = _VIEW_STATES.pop(_scene_key(scene), None)
    target = find_view3d_context(context)
    if state is None or target is None:
        return
    window, area, region, space = target
    region_3d = space.region_3d
    space.lock_camera = state["lock_camera"]
    if hasattr(space, "camera"):
        camera = _live_id(state.get("local_camera"))
        if camera is None and state.get("local_camera_name"):
            camera = bpy.data.objects.get(state["local_camera_name"])
        try:
            space.camera = camera
        except Exception:
            # A dead reference must not strand the viewport half-restored:
            # the chrome and view restore below still have to run.
            pass
    # Region setters initialize native areas using the RNA context. Bind
    # that context to the live target too, not a pre-fullscreen override.
    with context.temp_override(window=window, area=area, region=region):
        for name, value in state.get("chrome", {}).items():
            if hasattr(space, name) and getattr(space, name) != value:
                setattr(space, name, value)
        overlay = getattr(space, "overlay", None)
        for name, value in state.get("overlay", {}).items():
            if overlay is not None and hasattr(overlay, name) and getattr(overlay, name) != value:
                setattr(overlay, name, value)
    region_3d.view_perspective = state["view_perspective"]
    if state["view_perspective"] != 'CAMERA':
        region_3d.view_location = state["view_location"]
        region_3d.view_rotation = state["view_rotation"]
        region_3d.view_distance = state["view_distance"]
    for name, value in state.get("camera_framing", {}).items():
        setattr(region_3d, name, value)
    for name, value in state.get("gizmos", {}).items():
        setattr(space, name, value)
    restore_selection(context, state.get("selection"))
    # Hand the scene's preview range back: directing scoped it to a shot's
    # beats, and leaving it that way confines the user's own playback to
    # whichever shot they happened to look at last.
    preview = state.get("preview_range", {})
    write_preview_range(
        scene, preview.get("frame_preview_start"), preview.get("frame_preview_end")
    )
    if "use_preview_range" in preview:
        # Last: the flag decides whether the range above is even in force,
        # and every write here is an undo push and a file dirty flag.
        try:
            if getattr(scene, "use_preview_range") != preview["use_preview_range"]:
                scene.use_preview_range = preview["use_preview_range"]
        except (AttributeError, TypeError):
            pass
    area.tag_redraw()


def level_camera_horizon(camera) -> bool:
    """Remove camera roll while preserving the view direction ("Fix Z").

    Walk navigation never adds roll, but it preserves any roll the camera
    already carries, which leaves directors stuck slightly tilted with no
    obvious way back to level. Skips near-vertical views where "level" is
    undefined.
    """
    from mathutils import Vector

    matrix = camera.matrix_world
    forward = -Vector((matrix[0][2], matrix[1][2], matrix[2][2]))
    if forward.length < 1e-6:
        return False
    forward.normalize()
    if abs(forward.z) > 0.999:
        return False
    leveled = forward.to_track_quat('-Z', 'Y').to_matrix().to_4x4()
    leveled.translation = matrix.translation.copy()
    camera.matrix_world = leveled
    return True


def set_walk_active(context, running: bool) -> None:
    """Publish whether Blender's own walk is running.

    The Cinema top strip swaps its shortcut hints on this: at rest it
    advertises only O, I and N, and while walking it advertises walk's own
    keys. A hint is a promise, so the flag has to be the truth — set when
    the supervisor attaches and cleared on every exit, including a cancel.
    """
    state = getattr(getattr(context, "scene", None), "mixar_director", None)
    if state is None:
        return
    try:
        if state.walk_active != running:
            state.walk_active = running
    except (AttributeError, ReferenceError):
        pass


#: The Cinema walk's operator id. Native (`view3d_director_walk.cc`), and
#: NOT `view3d.walk`: Blender's own turns the camera on every mouse motion
#: and exits on a left click, which makes the one gesture a director reaches
#: for — click and drag to look — the gesture that ends the walk. See that
#: file for why it is a small native modal rather than a fork of upstream's.
WALK_OPERATOR = "MIXAR_OT_director_walk"

#: Blender's own walk, which EXPLORE runs: Explore flies the viewport, and
#: free-flying a viewport is exactly what `view3d.walk` is for. The two ids
#: are not interchangeable — a supervisor watching the wrong one sees "walk
#: finished" on its first modal event and tears the session down underneath
#: a walk that is still running.
NATIVE_WALK_OPERATOR = "VIEW3D_OT_walk"


def invoke_walk(context, camera):
    """Invoke the Cinema walk in camera view.

    Returns ``(result, target)`` where target is the ``(window, area,
    region, space)`` tuple the walk was started in, so callers can
    supervise the running navigation.
    """
    target = enter_camera_view(context, camera, remember=False)
    window, area, region, space = target
    # Walk drives the camera THROUGH the view, so it needs the lock.
    # `enter_camera_view` above already holds it on for the whole session;
    # this is belt and braces for a viewport that was not entered through it.
    space.lock_camera = True
    state = getattr(context.scene, "mixar_director", None)
    if state is not None and getattr(state, "level_horizon", False):
        level_camera_horizon(camera)
    with context.temp_override(
        window=window,
        area=area,
        region=region,
        space_data=space,
    ):
        return bpy.ops.mixar.director_walk('INVOKE_DEFAULT'), target


def select_camera_object(context, camera) -> None:
    """Make *camera* the only selected, active object in the view layer.

    Precise gizmos and transform hotkeys follow the selection, so every
    deliberate switch of the directed camera must hand it over — otherwise
    a gizmo drag or G/R keeps editing the previous shot's camera. Called
    from shot/camera switches only, never from plain view entry: captures
    re-enter the camera view too, and stealing the selection there would
    break flows that act on the selected object (character Animation
    presets).
    """
    view_layer = getattr(context, "view_layer", None)
    objects = getattr(view_layer, "objects", None)
    if objects is None or camera is None:
        return
    try:
        for obj in list(getattr(objects, "selected", ()) or ()):
            obj.select_set(False)
        camera.select_set(True)
        objects.active = camera
    except (AttributeError, RuntimeError, ReferenceError):
        # Not linked into the active view layer (cross-scene shot) or a
        # dying reference during load/undo — selection is meaningless then.
        pass


def enter_precise_mode(context, camera) -> None:
    """Select the camera and expose native transform gizmos."""
    _window, area, _region, space = enter_camera_view(
        context, camera, remember=False,
    )
    space.lock_camera = False
    select_camera_object(context, camera)
    space.show_gizmo = True
    for attr in ("show_gizmo_object_translate", "show_gizmo_object_rotate"):
        if hasattr(space, attr):
            setattr(space, attr, True)
    area.tag_redraw()


def clear_runtime_state() -> None:
    _VIEW_STATES.clear()
