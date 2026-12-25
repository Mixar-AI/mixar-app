# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Freezing the viewport so the user can draw on it.

Arming mark mode captures the 3D viewport to a still, packs it into the
.blend, and draws it back over the region while navigation is blocked. The
viewport visibly becomes a paused frame you can mark up.

Freezing is not decoration. It buys three things that a live viewport cannot:

* **the pixels the user marked are the pixels the agent sees.** The still is
  attached to the turn, so there is no window in which an orbit, a redraw or
  a depsgraph tick can put the mark somewhere other than what was on screen.
* **marks stay valid while they are being drawn.** Multiple marks across one
  freeze share one frame of reference, so "move THIS over THERE" is two marks
  in the same coordinate system rather than two guesses in drifting ones.
* **an accidental orbit cannot silently invalidate a mark.** Without the
  block, a stray middle-drag mid-gesture would leave marks describing a view
  that no longer exists, with nothing on screen to say so.

The still is packed rather than left on disk: it lives in ``bpy.app.tempdir``,
which is cleaned when Blender exits, and a mark referencing a vanished image
would lose the one thing a VLM can actually read.
"""

from __future__ import annotations

import contextlib
import os
import time

import bpy

from mixar.config.logging_config import get_logger

from ..constants import (
    ANNOTATED_IMAGE_NAME,
    FROZEN_IMAGE_NAME,
    MARK_SERIAL_DIGITS,
)

logger = get_logger(__name__)


def frame_name(serial):
    """``mixar_mark_frame_0007`` — one datablock per freeze, not one reused.

    A fixed name looks tidy and is wrong: the frame is attached to a chat
    message by NAME, so re-arming would silently repoint an image an earlier
    message (and the backend's ``attachment_names``) already refers to. The
    user scrolls back and sees a different picture than the one they marked.
    """
    return f"{FROZEN_IMAGE_NAME}_{int(serial):0{MARK_SERIAL_DIGITS}d}"


def annotated_name(serial):
    """``mixar_mark_frame_annotated_0007`` — same reasoning as above."""
    return f"{ANNOTATED_IMAGE_NAME}_{int(serial):0{MARK_SERIAL_DIGITS}d}"


def window_resizing(context):
    """Whether handlers are running from inside an OS window resize.

    macOS and Windows do not return to the main loop while a window edge is
    dragged, so the window manager runs timers and modal handlers from inside
    the resize callback. On macOS, ``render.opengl`` drains the Metal render
    boundary's autorelease pool, which sits beneath AppKit's resize loop pool.
    That also pops AppKit's pool, and macOS kills the app. Captures wait for
    the first main-loop tick after the resize.
    """
    wm = getattr(context, "window_manager", None)
    return getattr(wm, "mixar_window_resizing", False) is True


#: The engines an offscreen viewport render draws. Any other (Cycles, a Hydra
#: delegate, an add-on's) draws itself, and only into the region on screen.
OFFSCREEN_ENGINES = ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH")

# True while the frozen region is redrawn for a capture: the overlay stays out
# of it, or a re-freeze would bake the previous still and ink into the new one.
capturing_display = False


def _capture_display(context, window, area, region, path, name):
    """Freeze the frame *region* shows, for an engine of its own (Cycles).

    ``render.opengl`` draws a viewport offscreen, and Blender leaves an
    external render engine out of an offscreen draw: its still was the grid
    over black. The region's own draw has the render in it, so it is drawn
    once more without the Sketch overlay and read back. Nothing in the scene
    changes, so the engine does not start its render again.
    """
    global capturing_display
    capturing_display = True
    try:
        with context.temp_override(window=window, area=area, region=region):
            saved = window.mixar_region_capture(filepath=path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scribble mark: viewport capture failed: %s", exc, exc_info=True)
        saved = False
    finally:
        capturing_display = False
    if not saved:
        logger.warning("Scribble mark: capture produced no file at %s", path)
        return None
    return _load_packed(path, name)


def capture_region_still(context, window, area, region, name, *, display=False):
    """Render *region*'s view to a packed image datablock. Returns its name.

    Returns None on failure; the caller reports that and refuses to arm,
    because a mark mode with nothing frozen under it would let the user draw
    on a live viewport that then moves.
    """
    if window_resizing(context):
        logger.warning("Scribble mark: refusing a viewport capture during a window resize")
        return None

    from mixar.modules.space_mixie_chat.core.image_utils import (
        get_mixar_screenshots_dir,
    )

    scene = context.scene
    path = os.path.join(
        get_mixar_screenshots_dir(),
        f"mixar_mark_{os.getpid()}_{int(time.time() * 1000)}.png",
    )

    render = scene.render
    if display or (area.spaces.active.shading.type == "RENDERED"
            and render.engine not in OFFSCREEN_ENGINES):
        return _capture_display(context, window, area, region, path, name)

    settings = render.image_settings
    saved = {
        "filepath": render.filepath,
        "resolution_x": render.resolution_x,
        "resolution_y": render.resolution_y,
        "resolution_percentage": render.resolution_percentage,
        "file_format": settings.file_format,
        "media_type": getattr(settings, "media_type", None),
    }

    try:
        render.filepath = path
        render.resolution_x = max(1, int(region.width))
        render.resolution_y = max(1, int(region.height))
        # 100% or the still is a different size from the region the marks were
        # captured in, and every normalized coordinate shifts against it.
        render.resolution_percentage = 100
        # media_type BEFORE file_format: on Blender 5 a scene whose output is
        # FFMPEG rejects PNG outright until the media type is IMAGE, so arming
        # would die on any scene that has been through Director's guide render
        # or that the user simply configured for video. The Director render
        # path documents the same ordering.
        if saved["media_type"] is not None:
            settings.media_type = "IMAGE"
        settings.file_format = "PNG"

        # view_context=True renders THIS viewport's shading and framing rather
        # than the scene camera. The override must name the WINDOW as well as
        # the area: the area can live in a different window from the one the
        # operator was invoked in (the Agent Bubble is its own window), and an
        # area/region override that disagrees with the context window is not a
        # coherent context.
        with context.temp_override(window=window, area=area, region=region), \
                _camera_view_matches_region(scene, area, region):
            bpy.ops.render.opengl(write_still=True, view_context=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scribble mark: viewport capture failed: %s", exc, exc_info=True)
        return None
    finally:
        render.filepath = saved["filepath"]
        render.resolution_x = saved["resolution_x"]
        render.resolution_y = saved["resolution_y"]
        render.resolution_percentage = saved["resolution_percentage"]
        # Restore media_type BEFORE file_format, mirroring the set order: a
        # legacy FFMPEG scene rejects its own saved format while the media
        # type still says IMAGE.
        if saved["media_type"] is not None:
            settings.media_type = saved["media_type"]
        settings.file_format = saved["file_format"]

    if not os.path.exists(path):
        logger.warning("Scribble mark: capture produced no file at %s", path)
        return None

    return _load_packed(path, name)


@contextlib.contextmanager
def _camera_view_matches_region(scene, area, region):
    """In CAMERA view, render the whole region rather than the camera frame.

    The region shows the view camera's frame letterboxed, panned and zoomed
    inside it, while ``render.opengl`` in camera view renders only that
    frame — so the still would not line up with what the user draws on. For
    the capture, the view looks through a stand-in camera that frames the
    region exactly (same position and lens, wider field, shift for the pan;
    ``view_bake.camera_data_for_region``), at the region's resolution. The
    still is then the region pixel for pixel, as in any other view, and
    everything downstream (normalized ink, live-region raycasts, the baked
    view camera) is unchanged. Outside camera view this does nothing.
    """
    space = area.spaces.active
    rv3d = getattr(space, "region_3d", None)
    if getattr(rv3d, "view_perspective", "") != "CAMERA":
        yield
        return
    # render.opengl reads the VIEW's camera (``v3d->camera``, RNA
    # ``space.camera``). It can be any object — Ctrl+Numpad0 looks through a
    # light or a mesh — and the region letterboxes its frame all the same.
    source = space.camera or scene.camera
    if source is None:
        yield
        return

    from .view_bake import camera_data_for_region

    if getattr(source, "type", "") == "CAMERA":
        clip = (source.data.clip_start, source.data.clip_end)
    else:
        clip = (space.clip_start, space.clip_end)
    previous, previous_scene_camera = space.camera, scene.camera
    # Looking through the stand-in turns a real camera into an object in
    # front of it; its wireframe would land in the still the agent reads.
    # Anything else (a light, a mesh) stays: it shows in the live view too,
    # and hiding a light would change the shading.
    layer = getattr(bpy.context, "view_layer", None)
    hidden = (getattr(source, "type", "") == "CAMERA"
              and _hide_in_view_layer(source, layer))
    data = temp = None
    try:
        data = camera_data_for_region(
            "mixar_mark_capture_cam", rv3d, region, space, clip=clip)
        temp = bpy.data.objects.new("mixar_mark_capture_cam", data)
        temp.matrix_world = rv3d.view_matrix.inverted_safe()
        scene.collection.objects.link(temp)
        space.camera = temp
        yield
    finally:
        # The view (and, when it follows the scene camera, the scene) first,
        # before anything that can raise: with ``use_local_camera`` off,
        # writing space.camera also writes scene.camera, so the stand-in was
        # the scene camera for the capture.
        _quietly(setattr, space, "camera", previous)
        if scene.camera != previous_scene_camera:
            _quietly(setattr, scene, "camera", previous_scene_camera)
        if hidden:
            _quietly(source.hide_set, False, view_layer=layer)
        if temp is not None:
            _quietly(bpy.data.objects.remove, temp, do_unlink=True)
        if data is not None:
            _quietly(bpy.data.cameras.remove, data)


def _hide_in_view_layer(obj, layer):
    """Hide *obj* in *layer* for the capture. True only if it was hidden now.

    ``hide_set(True)`` raises for an object with no Base in the layer (its
    collection excluded, say), and that used to fail the whole capture."""
    if layer is None:
        return False
    try:
        if layer.objects.get(obj.name) != obj or obj.hide_get(view_layer=layer):
            return False
        obj.hide_set(True, view_layer=layer)
        return True
    except Exception as exc:  # noqa: BLE001 — a visible wireframe beats no still
        logger.debug("Scribble mark: could not hide %s for the capture: %s", obj.name, exc)
        return False


def _quietly(func, *args, **kwargs):
    """One restore step; a failure is logged and never skips the next one."""
    try:
        func(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scribble mark: capture camera restore step failed: %s", exc)


def _load_packed(path, name):
    """Load *path* into ``bpy.data.images`` under *name*, packed.

    Goes through the shared ``load_image_from_file`` rather than repeating
    load/name/pack/clear-filepath here: that helper already sets the sRGB
    colorspace and clears the temp path (Blender otherwise tries to re-read a
    file we are about to delete), and a second copy of those four steps is a
    second place for them to drift.

    The previous frozen frame is released first: one freeze is live at a time,
    and keeping every past capture would grow the .blend without bound.
    """
    from mixar.modules.common.utils.image_utils import load_image_from_file

    release(name)
    try:
        return load_image_from_file(path, name).name
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scribble mark: could not pack frozen frame: %s", exc)
        return None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def release(name):
    """Drop a frozen frame datablock if it exists. Never raises."""
    try:
        existing = bpy.data.images.get(name)
        if existing is not None:
            bpy.data.images.remove(existing)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Scribble mark: could not release frozen frame %s: %s",
                     name, exc)


def get_image(name):
    """A frozen frame datablock by name, or None."""
    return bpy.data.images.get(name) if name else None
