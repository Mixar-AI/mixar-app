# SPDX-FileCopyrightText: 2024 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compositor-based image processing effects for baking.

This module contains image processing functions that use Blender's compositor
for effects like blur, denoise, and dither.
"""

from mixar.config.logging_config import get_logger

import os
import tempfile
import time
from contextlib import ExitStack, contextmanager

import bpy
import numpy

from ....core.element.update_image import (
    copy_image_channel_pixels,
    copy_image_pixels,
)
from ....utils.blender_commons import (
    get_srgb_name,
    is_bl_newer_than,
    remove_datablock,
)
from ...udim.udim_utils import swap_tile
from ...udim.udim_utils_io import pack_udim, save_udim
from .bake_scene_settings import (
    get_compositor_node_tree,
    get_compositor_output_node,
)
from .bake_settings_manager import (
    prepare_composite_settings,
    recover_composite_settings,
)

logger = get_logger(__name__)


@contextmanager
def _composite_scene(image):
    """Work in a temporary compositor scene.

    The window shows that scene meanwhile, so whatever happens inside, the
    artist's own scene has to come back.
    """
    book = prepare_composite_settings(use_hdr=image.is_float)
    try:
        # Create context override with temp scene
        ctx_override = dict(book.get("window_ctx") or {})
        ctx_override['scene'] = bpy.data.scenes.get(book['temp_scene_name'])
        with bpy.context.temp_override(**ctx_override):
            yield bpy.context.scene
    finally:
        recover_composite_settings(book)


def _opaque_output(tree, color):
    """Return *color* with its alpha replaced by 1, its RGB untouched."""
    separate = tree.nodes.new("CompositorNodeSeparateColor")
    combine = tree.nodes.new("CompositorNodeCombineColor")
    combine.inputs["Alpha"].default_value = 1.0
    tree.links.new(color, separate.inputs[0])
    for name in ("Red", "Green", "Blue"):
        tree.links.new(separate.outputs[name], combine.inputs[name])
    return combine.outputs[0]


def blur_image(image, filter_type="GAUSS", size=10):
    """Apply blur effect to an image using compositor.

    Args:
        image: Blender image object to blur.
        filter_type (str, optional): Type of blur filter. Defaults to "GAUSS".
        size (int, optional): Blur size in pixels. Defaults to 10.

    Returns:
        Image: The blurred image object.
    """
    T = time.time()
    logger.info("BLUR: Doing Blur pass on %s...", image.name)

    with _composite_scene(image) as scene:

        # Set up compositor
        tree = get_compositor_node_tree(scene)
        composite = get_compositor_output_node(tree)
        blur = tree.nodes.new("CompositorNodeBlur")
        if hasattr(blur, "filter_type"):
            blur.filter_type = filter_type
        else:
            blur.inputs["Type"].default_value = BLUR_TYPE_MENU[filter_type]
        if is_bl_newer_than(4, 5):
            blur.inputs["Size"].default_value[0] = size
            blur.inputs["Size"].default_value[1] = size
        else:
            blur.size_x = int(size)
            blur.size_y = int(size)
        image_node = tree.nodes.new("CompositorNodeImage")
        image_node.image = image

        if image.colorspace_settings.name != get_srgb_name():
            # Plain values, not colors: keep them out of the sRGB display curve
            scene.view_settings.view_transform = "Raw"

        rgb = image_node.outputs[0]
        tree.links.new(rgb, blur.inputs["Image"])
        rgb = blur.outputs[0]
        tree.links.new(rgb, composite.inputs[0])

        _render_tiles(image, scene)

    logger.info(
        "BLUR: %s blur pass is done in %s seconds!",
        image.name,
        "{:0.2f}".format(time.time() - T),
    )
    return image


# Blender 5 turned the blur node's type into a menu socket with these item names
BLUR_TYPE_MENU = {
    "FLAT": "Flat",
    "TENT": "Tent",
    "QUAD": "Quadratic",
    "CUBIC": "Cubic",
    "GAUSS": "Gaussian",
    "FAST_GAUSS": "Fast Gaussian",
    "CATROM": "Catrom",
    "MITCH": "Mitch",
}


def _read_pixels(image):
    pixels = numpy.empty(len(image.pixels), dtype=numpy.float32)
    image.pixels.foreach_get(pixels)
    return pixels


def _restore_hidden_colors(image, before):
    """Put back the colors of fully transparent pixels, which an 8-bit render turns black.

    Texture filtering mixes them into the edges, so black would show as a dark halo.
    """
    after = _read_pixels(image)
    hidden = after[3::4] == 0.0
    if not hidden.any():
        return
    for channel in range(3):
        after[channel::4][hidden] = before[channel::4][hidden]
    image.pixels.foreach_set(after)
    image.update()


@contextmanager
def _active_tile(image, number, *, defer_save=False):
    """Always undo the on-disk swap, even if rendering or saving this tile fails."""
    if number == 1001:
        yield
        return
    swap_tile(image, 1001, number, defer_save=defer_save)
    try:
        yield
    finally:
        swap_tile(image, 1001, number, defer_save=defer_save)


def _render_tiles(image, scene):
    tiled = image.source == "TILED"
    numbers = [tile.number for tile in image.tiles] if tiled else [1001]
    repack = tiled and image.packed_file is not None
    if tiled:
        save_udim(image)
    try:
        for number in numbers:
            with _active_tile(image, number, defer_save=True):
                scene.render.resolution_x, scene.render.resolution_y = image.size
                _render_into(image, scene)
                if tiled:
                    # The inverse swap reloads from disk. Persist only completed tiles.
                    save_udim(image)
    finally:
        if repack:
            pack_udim(image)


def _render_result():
    # A cancelled operator leaves the previous render accessible.
    status = bpy.ops.render.render()
    if "FINISHED" not in status:
        raise RuntimeError(f"Compositor render returned {sorted(status)}")
    return next(img for img in bpy.data.images if img.type == "RENDER_RESULT")


def _render_into(image, scene):
    """Render the compositor scene and put the result in *image*.

    It has to go through a file: Blender reports the Render Result as an empty
    0x0 image and gives scripts no access to its pixels.
    """
    before = None if image.is_float else _read_pixels(image)
    render_result = _render_result()
    handle, filepath = tempfile.mkstemp(
        prefix="mixar_composite_", suffix=".exr" if image.is_float else ".png"
    )
    os.close(handle)
    rendered = None
    try:
        render_result.save_render(filepath, scene=scene)
        rendered = bpy.data.images.load(filepath)
        copy_image_pixels(rendered, image)
        if not image.is_float:
            _restore_hidden_colors(image, before)
    finally:
        if rendered:
            remove_datablock(bpy.data.images, rendered)
        os.remove(filepath)


def _filter_ao_grain(tree, denoised, alpha):
    """Reduce residual one-sample AO noise without smoothing the coverage mask."""
    smooth = tree.nodes.new("CompositorNodeBilateralblur")
    smooth.inputs["Size"].default_value = 2
    smooth.inputs["Threshold"].default_value = 0.1
    tree.links.new(denoised, smooth.inputs["Image"])
    tree.links.new(denoised, smooth.inputs["Determinator"])

    # The bilateral node filters all four channels. Coverage comes from the
    # unfiltered map so a UV island keeps its original silhouette.
    restore = tree.nodes.new("CompositorNodeSetAlpha")
    restore.inputs["Type"].default_value = "Replace Alpha"
    tree.links.new(smooth.outputs[0], restore.inputs["Image"])
    tree.links.new(alpha, restore.inputs["Alpha"])
    return restore.outputs[0]


def denoise_image(image, *, single_sample_ao=False):
    """Apply denoising effect to an image using compositor.

    Args:
        image: Blender image object to denoise.
        single_sample_ao: Apply a small edge-preserving filter to one-sample occlusion.

    Returns:
        Image: The denoised image object.
    """

    T = time.time()
    logger.info("DENOISE: Doing Denoise pass on %s...", image.name)

    with _composite_scene(image) as scene:

        # Set up compositor
        tree = get_compositor_node_tree(scene)
        composite = get_compositor_output_node(tree)
        denoise = tree.nodes.new("CompositorNodeDenoise")
        if is_bl_newer_than(5):
            denoise.inputs.get("HDR").default_value = image.is_float
        else:
            denoise.use_hdr = image.is_float
        image_node = tree.nodes.new("CompositorNodeImage")
        image_node.image = image

        if image.colorspace_settings.name != get_srgb_name():
            # Plain values, not colors: keep them out of the sRGB display curve
            scene.view_settings.view_transform = "Raw"

        rgb = image_node.outputs[0]
        tree.links.new(rgb, denoise.inputs["Image"])
        rgb = denoise.outputs[0]
        if single_sample_ao and is_bl_newer_than(5):
            rgb = _filter_ao_grain(tree, rgb, image_node.outputs["Alpha"])
        tree.links.new(rgb, composite.inputs[0])

        _render_tiles(image, scene)

    logger.info(
        "DENOISE: %s denoise pass is done in %s seconds!",
        image.name,
        "{:0.2f}".format(time.time() - T),
    )
    return image


def dither_image(image, dither_intensity=1.0, alpha_aware=True):
    """Apply dithering to a float image for reducing banding artifacts.

    Args:
        image: Blender image object to dither.
        dither_intensity (float, optional): Intensity of dithering effect. Defaults to 1.0.
        alpha_aware (bool, optional): Apply dithering considering alpha channel. Defaults to True.

    Returns:
        Image: The dithered image object or None if image is not float.
    """
    if not image.is_float:
        logger.warning(
            "DITHER: Cannot dither image '%s' since it's not a float image",
            image.name,
        )
        return

    T = time.time()
    logger.info("DITHER: Doing dithering pass on %s...", image.name)

    with ExitStack() as cleanup:
        directory = cleanup.enter_context(tempfile.TemporaryDirectory(prefix="mixar_dither_"))
        image = _dither_tiles(image, dither_intensity, alpha_aware, directory, cleanup)
    logger.info("DITHER: Finished in %.2f seconds", time.time() - T)
    return image


def _dither_tiles(image, dither_intensity, alpha_aware, directory, cleanup):
    with _composite_scene(image) as scene:

        # Set render to byte image
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.image_settings.color_depth = "8"
        scene.render.dither_intensity = dither_intensity

        # Set up compositor
        tree = get_compositor_node_tree(scene)
        if not tree:
            # Compositor not enabled - enable it
            scene.use_nodes = True
            tree = get_compositor_node_tree(scene)

        if not tree:
            # Still no tree - cannot proceed with dithering
            logger.warning("Could not get compositor node tree for dithering")
            return

        composite = get_compositor_output_node(tree)
        if not composite:
            logger.warning("Could not get compositor output node for dithering")
            return

        image_node = tree.nodes.new("CompositorNodeImage")
        image_node.image = image

        if image.source == "TILED":
            tilenums = [tile.number for tile in image.tiles]
        else:
            tilenums = [1001]

        # The output node lost its "use alpha" switch in Blender 5
        has_alpha_switch = hasattr(composite, "use_alpha")
        opaque = image_node.outputs[0]
        if alpha_aware and not has_alpha_switch:
            opaque = _opaque_output(tree, opaque)

        temp_images = []
        for tilenum in tilenums:
            with _active_tile(image, tilenum):
                scene.render.resolution_x, scene.render.resolution_y = image.size
                tree.links.new(opaque, composite.inputs[0])
                if alpha_aware and has_alpha_switch:
                    composite.use_alpha = False

                filepath = os.path.join(directory, f"{tilenum}.png")
                _render_result().save_render(filepath, scene=scene)
                temp_image = bpy.data.images.load(filepath)
                cleanup.callback(remove_datablock, bpy.data.images, temp_image)
                temp_images.append(temp_image)

                if alpha_aware:
                    if has_alpha_switch:
                        composite.use_alpha = True
                    tree.links.new(image_node.outputs[0], composite.inputs[0])
                    alpha_filepath = os.path.join(directory, f"{tilenum}_alpha.png")
                    _render_result().save_render(alpha_filepath, scene=scene)
                    alpha_image = bpy.data.images.load(alpha_filepath)
                    try:
                        copy_image_channel_pixels(alpha_image, temp_image, 3, 3)
                    finally:
                        remove_datablock(bpy.data.images, alpha_image)

    # Only replace the original once every colour and alpha pass has succeeded.
    from ...image_ops.image_ops_utils import toggle_image_bit_depth
    image = toggle_image_bit_depth(image, no_copy=True, force_srgb=True)
    for tilenum, temp_image in zip(tilenums, temp_images):
        with _active_tile(image, tilenum):
            copy_image_pixels(temp_image, image)
    return image
