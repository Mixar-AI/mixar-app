# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""The three views of a mask-tool result card, built off the main thread.

A Magic Select / Box / Lasso result lands as its own card that can show the
object cut out (the default), the black-and-white mask, or the source with the
mask drawn over it. All three are built here from the SOURCE pixels at their
full resolution and the tool's final mask, so the cut-out carries the user's
exact pixels rather than the model's re-rendered ones. No ``bpy``: this runs
on a worker thread and is unit-tested outside Blender.
"""

import io
from typing import Dict, Optional

from PIL import Image, ImageFilter

VIEW_CUTOUT = "CUTOUT"
VIEW_MASK = "MASK"
VIEW_OVERLAY = "OVERLAY"
VIEWS = (VIEW_CUTOUT, VIEW_MASK, VIEW_OVERLAY)

# Same palette as the source-card overlay (core/segment_overlay.py).
_FILL = (51, 204, 51)
_OUTLINE = (26, 128, 26)
_FILL_ALPHA = 0.5
_OUTLINE_ALPHA = 0.7


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def source_from_bytes(data: bytes) -> Image.Image:
    """Decode an encoded source image (packed or on disk) as RGBA."""
    image = Image.open(io.BytesIO(data))
    image.load()
    return image.convert("RGBA")


def source_from_pixels(pixels, width: int, height: int) -> Image.Image:
    """RGBA image from Blender's flat float ``Image.pixels`` (bottom-up rows)."""
    import numpy as np

    array = np.asarray(pixels, dtype=np.float32).reshape(height, width, 4)
    array = np.clip(np.flipud(array) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(array, "RGBA")


def mask_at(mask_png: bytes, size) -> Image.Image:
    """The tool's mask PNG as a binary ``L`` image at *size*."""
    mask = Image.open(io.BytesIO(mask_png))
    mask.load()
    mask = mask.convert("L")
    if mask.size != tuple(size):
        mask = mask.resize(tuple(size), Image.BILINEAR)
    return mask.point(lambda v: 255 if v >= 128 else 0)


def _overlay(source: Image.Image, mask: Image.Image) -> Image.Image:
    rgb = source.convert("RGB")
    edge = mask.filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v else 0)
    width = max(1, round(max(source.size) * 0.002)) * 2 + 1
    if width > 1:
        edge = edge.filter(ImageFilter.MaxFilter(width))
    fill = Image.blend(rgb, Image.new("RGB", rgb.size, _FILL), _FILL_ALPHA)
    outline = Image.blend(rgb, Image.new("RGB", rgb.size, _OUTLINE), _OUTLINE_ALPHA)
    out = Image.composite(fill, rgb, mask)
    out = Image.composite(outline, out, edge)
    return out


def compose_views(source: Image.Image, mask_png: bytes) -> Dict[str, bytes]:
    """``{CUTOUT, MASK, OVERLAY: png bytes}`` at the source's size.

    Raises ``ValueError`` when the mask selects nothing.
    """
    source = source.convert("RGBA")
    mask = mask_at(mask_png, source.size)
    if mask.getbbox() is None:
        raise ValueError("No object in the selection: empty mask")
    cutout = source.copy()
    # Keep any transparency the source already had outside the object too.
    from PIL import ImageChops

    cutout.putalpha(ImageChops.multiply(source.getchannel("A"), mask))
    return {
        VIEW_CUTOUT: _png(cutout),
        VIEW_MASK: _png(mask),
        VIEW_OVERLAY: _png(_overlay(source, mask)),
    }


def build_views(
    mask_png: bytes,
    *,
    source_bytes: Optional[bytes] = None,
    pixels=None,
    size=None,
) -> Dict[str, bytes]:
    """Decode whichever source the main thread could hand over, then compose."""
    if source_bytes:
        source = source_from_bytes(source_bytes)
    elif pixels is not None and size:
        source = source_from_pixels(pixels, int(size[0]), int(size[1]))
    else:
        raise ValueError("The source image could not be read")
    return compose_views(source, mask_png)
