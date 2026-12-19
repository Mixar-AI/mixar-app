# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Write an image datablock to disk with its colours unchanged.

``Image.save_render`` encodes with the SCENE's output settings, including its
colour management. On a user scene that is the AgX view transform, a filmic
tone curve meant for 3D renders: saving a generated picture through it turned
white (250,250,245) into grey (195,195,193) and greyed skin and fabric, so a
downloaded or copied moodboard image looked washed out next to the board.
Saving through ``upload_export_scene`` (Standard view, no look, sRGB) writes
the pixels as they are, in the format the destination's extension names.
"""

from __future__ import annotations

import os

from .image_utils import upload_export_scene

#: Extension -> Blender file format for stills a user can save to.
_FORMATS = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".tga": "TARGA",
    ".bmp": "BMP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
}

#: Quality for a user-chosen JPEG export (uploads use their own, lower value).
EXPORT_JPEG_QUALITY = 95


def file_format_for_path(filepath: str, default: str = "PNG") -> str:
    """The Blender file format the extension of *filepath* asks for."""
    return _FORMATS.get(os.path.splitext(filepath)[1].lower(), default)


def save_image_unchanged(image, filepath: str, file_format: str | None = None) -> None:
    """Save *image* to *filepath* exactly as it looks, never tone-mapped."""
    fmt = file_format or file_format_for_path(filepath)
    with upload_export_scene(fmt, EXPORT_JPEG_QUALITY) as scene:
        settings = scene.render.image_settings
        if fmt != "JPEG":
            settings.color_mode = "RGBA" if image.channels == 4 else "RGB"
        image.save_render(filepath, scene=scene)
