# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


"""Write baked textures without applying the artist's display look."""

import os

import bpy

from mixar.config.logging_config import get_logger
from ...utils.bake_utils import sanitize_filename

logger = get_logger(__name__)


def _save(files, file_format):
    """Use one unlinked settings scene per batch. No writes to the open scene."""
    if not files:
        return 0
    written = 0
    scene = None
    try:
        scene = bpy.data.scenes.new("Mixar Texture Export")
        # save_render still handles the image's own colour space and data
        # channels. A render look such as AgX would remap the baked colours.
        scene.display_settings.display_device = 'sRGB'
        scene.view_settings.view_transform = 'Standard'
        scene.view_settings.look = 'None'
        scene.view_settings.exposure = 0
        scene.view_settings.gamma = 1
        scene.render.dither_intensity = 0
        settings = scene.render.image_settings
        settings.file_format = file_format
        if file_format == 'PNG':
            settings.compression = 15
        elif file_format == 'JPEG':
            settings.quality = 90

        for image, path in files:
            try:
                alpha = file_format != 'JPEG' and image.channels == 4
                settings.color_mode = 'RGBA' if alpha else 'RGB'
                if file_format == 'OPEN_EXR':
                    settings.color_depth = '32'
                elif file_format in {'PNG', 'TIFF'} and image.is_float:
                    settings.color_depth = '16'
                else:
                    settings.color_depth = '8'
                image.save_render(path, scene=scene)
                written += 1
            except Exception as exc:
                logger.error("[BakeExport] Error saving image: %s", exc)
    except Exception as exc:
        logger.error("[BakeExport] Cannot configure image format: %s", exc)
    finally:
        if scene is not None:
            bpy.data.scenes.remove(scene)
    return written


def save_baked_image(image, filepath, file_format):
    return bool(_save([(image, filepath)], file_format))


def save_baked_set(named_images, directory, extension, file_format):
    """Keep channels distinct even when sanitising names on case-insensitive disks."""
    files = []
    used = set()
    for name, image in named_images:
        base = stem = sanitize_filename(name)
        suffix = 2
        while stem.casefold() in used:
            stem = f"{base}-{suffix}"
            suffix += 1
        used.add(stem.casefold())
        files.append((image, os.path.join(directory, stem + extension)))
    return _save(files, file_format)
