# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Drawing the marks onto a copy of the frozen frame.

The agent gets the frame **twice**: clean, and with the marks on it. That
split is not tidiness — burning the annotation into the only image you send
is a real failure. Everything downstream that consumes an image consumes this
one, and a generation model handed a picture with an annotation loop drawn on it
will faithfully reproduce the loop. It is the same lesson the ordered
reference-image contract already encodes by keeping ``component_cutout``
beside ``selection_mask`` instead of merging them.

The annotated copy exists for the vision half of the agent: it is what lets a
model *see* what the user circled, in context, at a glance. The clean copy is
what any generation step should actually work from.

Ink is drawn as a dark casing under a neutral gray core, because a single-colour
stroke that reads on a light clay render disappears on a dark material
preview, and the frozen frame can be either.

What is drawn is the RAW INK — each stroke the user put down — not the
gesture polygon. The polygon is a convex hull for every gesture but a loop,
and a hull of a sketched car is a blob: the picture the agent was shown of a
road with cars and trees was a row of blobs, which is a large part of why it
built something else. Records from before strokes were stored fall back to
the polygon.
"""

from __future__ import annotations

import io
import os
import time

from mixar.config.logging_config import get_logger
from mixar.modules.common.core.theme_colors import sketch_ink_color

logger = get_logger(__name__)

#: Neutral gray core and dark casing, in PIL's 0-255 RGB.
INK_CASING = (20, 20, 20)

#: Casing is this many pixels wider than the core on each side.
CASING_PAD = 2

#: Core stroke width at a 1080-tall frame; scaled with the frame so a 4K
#: capture does not get a hairline.
BASE_WIDTH = 3.0
REFERENCE_HEIGHT = 1080.0


def render_annotated(image, marks, name):
    """Draw *marks* over a copy of *image*. Returns the new datablock's name.

    Returns None on any failure — the marks' resolved data is the load-bearing
    part of the payload, and losing the illustration must never lose the turn.
    """
    ink = tuple(round(c * 255) for c in sketch_ink_color()[:3])
    from .feedback_theme import pin_colors
    frame = paint(_source_bytes(image), marks, ink, pin_colors())
    return _pack_result(frame, name) if frame else None


def paint(source, marks, ink, pin_colors):
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        logger.info("Scribble mark: PIL unavailable, sending the clean frame only")
        return None

    if not source:
        return None

    try:
        with Image.open(io.BytesIO(source)) as opened:
            frame = opened.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scribble mark: could not decode frozen frame: %s", exc)
        return None

    width, height = frame.size
    if width <= 0 or height <= 0:
        return None

    scale = max(1.0, height / REFERENCE_HEIGHT)
    core_width = max(2, int(round(BASE_WIDTH * scale)))
    casing_width = core_width + CASING_PAD * 2

    draw = ImageDraw.Draw(frame)
    for mark in marks:
        for points in _mark_polylines(mark, width, height):
            if len(points) < 2:
                _draw_dot(draw, points, casing_width, core_width, ink)
                continue
            # Casing first, core over it — one pass each, so the join between
            # segments does not show the casing through the core.
            draw.line(points, fill=INK_CASING, width=casing_width, joint="curve")
            draw.line(points, fill=ink, width=core_width, joint="curve")

    numbered = [m for m in marks if m.get('pin')]
    if numbered:
        from .feedback_pins import pins
        fill, text = pin_colors
        for index, x, cy, r in pins(numbered, width, height, scale):
            y = height - cy
            draw.ellipse((x-r, y-r, x+r, y+r), fill=fill, outline=text, width=2)
            draw.text((x, y), str(index), fill=text, anchor="mm", font_size=int(16*scale))

    return frame


def _mark_polylines(mark, width, height):
    """A mark's ink as PIL polylines: its raw strokes, else its outline.

    Two conversions at once, and both matter: normalized to pixels, and
    ``v`` bottom-up (the payload's convention, matching the backend
    localizer) to PIL's top-down rows. Skipping the flip draws every mark
    mirrored across the horizon.
    """
    strokes = [s for s in (mark.get("strokes") or []) if s]
    if strokes:
        return [_to_pil(stroke, width, height) for stroke in strokes]

    region = mark.get("region") or {}
    polygon = region.get("polygon") or []
    if len(polygon) >= 2:
        points = _to_pil(polygon, width, height)
        if mark.get("closed") and len(points) >= 3:
            points.append(points[0])
        return [points]

    anchor = region.get("anchor")
    return [_to_pil([anchor], width, height)] if anchor else []


def _to_pil(points, width, height):
    return [(float(u) * width, (1.0 - float(v)) * height) for u, v in points]


def _draw_dot(draw, points, casing_width, core_width, ink):
    """A tap: no outline to trace, so it is drawn as a ring."""
    if not points:
        return
    x, y = points[0]
    outer = casing_width * 2
    inner = core_width * 2
    draw.ellipse([x - outer, y - outer, x + outer, y + outer], outline=INK_CASING,
                 width=max(1, casing_width // 2))
    draw.ellipse([x - inner, y - inner, x + inner, y + inner], outline=ink,
                 width=max(1, core_width // 2))


def _source_bytes(image):
    """Encoded bytes of a packed image datablock, or None.

    Read from ``packed_file`` rather than ``image.pixels``: the frame is a
    full-screen capture, and a float ``foreach_get`` over it is tens of
    megabytes plus a re-encode for a picture we already have losslessly.
    """
    try:
        packed = getattr(image, "packed_file", None)
        if packed is not None and packed.data:
            return bytes(packed.data)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Scribble mark: packed frame unreadable: %s", exc)

    try:
        import bpy
        path = bpy.path.abspath(image.filepath_raw or image.filepath or "")
        if path and os.path.isfile(path):
            with open(path, "rb") as handle:
                return handle.read()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Scribble mark: frozen frame file unreadable: %s", exc)
    return None


def _pack_result(frame, name):
    """Write the annotated frame into ``bpy.data.images``, packed."""
    import bpy

    from mixar.modules.common.utils.image_utils import load_image_from_file
    from mixar.modules.space_mixie_chat.core.image_utils import (
        get_mixar_screenshots_dir,
    )

    path = os.path.join(
        get_mixar_screenshots_dir(),
        f"mixar_mark_annotated_{os.getpid()}_{int(time.time() * 1000)}.png",
    )
    try:
        frame.save(path, format="PNG", compress_level=1)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scribble mark: could not write annotated frame: %s", exc)
        return None

    try:
        existing = bpy.data.images.get(name)
        if existing is not None:
            bpy.data.images.remove(existing)
        # Shared loader: sRGB colorspace, packed, and the temp path cleared so
        # Blender never tries to re-read the file removed below.
        return load_image_from_file(path, name).name
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scribble mark: could not pack annotated frame: %s", exc)
        return None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
