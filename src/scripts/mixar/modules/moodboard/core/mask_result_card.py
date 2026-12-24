# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Land a mask-tool result as its own card beside the source still.

Magic Select, Box and Lasso keep their segment on the source image (Edit
Masked Area, Character Parts and the segments list read it there) but no
longer paint it over the source. The visible result is a NEW card showing the
object cut out; its action row switches it to the black-and-white mask or the
source with the mask drawn over it (``ui/operators/mask_view_ops.py``).

Main thread: read the source (packed bytes, a file path, or the pixels as a
last resort) and the final mask. Worker: build the three PNGs
(``mask_result_images``) and write them to temp files. Main thread again, from
a timer registered here: load and pack them and add the card. The worker never
touches ``bpy``.
"""

import os
import queue
import tempfile
import threading
from typing import Optional

import bpy

from mixar.config.logging_config import get_logger

from . import mask_result_images as views

logger = get_logger(__name__)

_POLL_SECONDS = 0.1
_SUFFIX = {views.VIEW_CUTOUT: "cutout", views.VIEW_MASK: "mask", views.VIEW_OVERLAY: "overlay"}

_landed: "queue.SimpleQueue[tuple]" = queue.SimpleQueue()
_pending = 0
_pumping = False


def view_property(view: str) -> str:
    """The image item's pointer property that holds *view*'s image."""
    return f"mask_view_{_SUFFIX[view]}"


def _stem(name: str) -> str:
    return name.rsplit(".", 1)[0] if "." in name else name


def _source_input(image) -> dict:
    """What the worker needs to decode the source at full resolution."""
    packed = getattr(image, "packed_file", None)
    if packed is not None:
        return {"source_bytes": bytes(packed.data)}
    if image.source == 'FILE' and not image.is_dirty and image.filepath:
        path = bpy.path.abspath(image.filepath)
        if os.path.isfile(path):
            return {"path": path}
    import numpy as np

    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return {"pixels": pixels, "size": (width, height)}


def _build(mask_png: bytes, source: dict) -> dict:
    """Worker: the three views as temp PNG paths."""
    if "path" in source:
        with open(source.pop("path"), "rb") as handle:
            source["source_bytes"] = handle.read()
    pngs = views.build_views(mask_png, **source)
    paths = {}
    for view, data in pngs.items():
        fd, path = tempfile.mkstemp(suffix=f"_{_SUFFIX[view]}.png", prefix="mixar_mask_")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        paths[view] = path
    return paths


def add_mask_result_card(scene, img_item, mask_png: bytes, label: str = "") -> bool:
    """Queue the result card for *img_item*'s new mask. Main thread only."""
    global _pending
    image = getattr(img_item, "image", None)
    if image is None or not mask_png:
        return False
    try:
        source = _source_input(image)
    except Exception as exc:  # noqa: BLE001 — the segment itself already landed
        logger.warning("[MaskResult] could not read %s: %s", image.name, exc)
        return False
    request = (scene.name, scene.session_uid, img_item.node_id, image.name, label)

    def work():
        try:
            outcome = (request, _build(mask_png, source), "")
        except Exception as exc:  # noqa: BLE001
            outcome = (request, None, str(exc))
        _landed.put(outcome)

    _pending += 1
    _ensure_pump()
    threading.Thread(target=work, name="mixar-mask-result", daemon=True).start()
    return True


def _ensure_pump() -> None:
    global _pumping
    if not _pumping:
        _pumping = True
        bpy.app.timers.register(_pump, first_interval=_POLL_SECONDS, persistent=True)


def _pump() -> Optional[float]:
    global _pending, _pumping
    # A landing includes packing and a tab undo push. Yield between cards.
    try:
        request, paths, error = _landed.get_nowait()
    except queue.Empty:
        pass
    else:
        _pending = max(0, _pending - 1)
        if paths is None:
            logger.warning("[MaskResult] views failed: %s", error)
        else:
            try:
                _land(request, paths)
            except Exception as exc:  # noqa: BLE001
                logger.error("[MaskResult] could not add the card: %s", exc, exc_info=True)
            finally:
                for path in paths.values():
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
    if _pending == 0:
        _pumping = False
        return None
    return _POLL_SECONDS


def _find_source(scene, node_id: str, image_name: str):
    for item in getattr(scene, "mixie_moodboard_images", ()):
        image = getattr(item, "image", None)
        if image is not None and (item.node_id == node_id if node_id else image.name == image_name):
            return item
    return None


def _land(request, paths: dict) -> None:
    scene_name, uid, node_id, image_name, label = request
    scene = bpy.data.scenes.get(scene_name)
    source = _find_source(scene, node_id, image_name) if scene and scene.session_uid == uid else None
    if source is None:
        return  # the file was replaced or the source removed meanwhile
    base = f"{_stem(image_name)}_{label}".rstrip("_") if label else _stem(image_name)
    images = {}
    for view, path in paths.items():
        image = bpy.data.images.load(path, check_existing=False)
        image.name = f"{base}_{_SUFFIX[view]}"[:60]
        image.pack()
        image.filepath_raw = ""
        images[view] = image

    from ...common.utils.image_utils import add_image_to_moodboard
    from .moodboard_utils import (
        ensure_moodboard_region_visible,
        find_free_moodboard_position,
        get_moodboard_image_display_size,
        stamp_moodboard_item_added,
    )

    cutout = images[views.VIEW_CUTOUT]
    item = add_image_to_moodboard(
        cutout, position_x=0.0, position_y=0.0, scale=source.scale, scene=scene,
    )
    if not item.node_id:
        from .node_graph import new_node_id

        item.node_id = new_node_id()  # the view button addresses the card by it
    for view, image in images.items():
        setattr(item, view_property(view), image)
    item.mask_view_mode = views.VIEW_CUTOUT

    # Beside the source, nudged off anything already there.
    src_w, src_h = get_moodboard_image_display_size(source.image, source.scale)
    new_w, new_h = get_moodboard_image_display_size(cutout, item.scale)
    item.position_x, item.position_y = find_free_moodboard_position(
        new_w, new_h,
        source.position_x + src_w + 40.0 + new_w / 2.0,
        source.position_y + src_h / 2.0,
        scene=scene,
        exclude_index=len(scene.mixie_moodboard_images) - 1,
    )
    if scene == bpy.context.scene:
        ensure_moodboard_region_visible(item.position_x, item.position_y, new_w, new_h)
    stamp_moodboard_item_added(item)
    try:
        from ...common.utils.undo import push_undo_step
        push_undo_step("Mask Result", scene=scene)
    except Exception:  # noqa: BLE001 — no undo stack in background runs
        pass
    from .canvas_context import redraw_moodboard_canvases

    redraw_moodboard_canvases()
