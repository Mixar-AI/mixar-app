# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Vectorize results: keep the SVG with its preview card and save it to disk.

The ``svg`` image task returns a PNG preview (the card) and the SVG itself as
a short-lived URL. The SVG text is fetched off the main thread and stored on
the preview image as the ``mixar_svg`` property, so it travels with the .blend
and Save SVG works after the link has expired.
"""

import threading
from ...core.result_fetch import fetch

import bpy
from bpy.props import StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ExportHelper

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import rpt_

from .image_task_ops import selected_still

logger = get_logger(__name__)

SVG_PROP = "mixar_svg"
_MAX_SVG_BYTES = 32 * 1024 * 1024


def _first_image(names: str):
    image = bpy.data.images.get(names)
    if image is None and names:
        image = bpy.data.images.get(names.split(", ")[0])
    return image


def keep_svg_hook(job, names: str) -> None:
    """``on_images_added`` hook: attach the job's SVG to its preview card."""
    urls = list(getattr(job, "svg_urls", None) or ())
    image = _first_image(names)
    if not urls or image is None:
        return
    image_name = image.name
    box = {}

    def fetch():
        # Worker: no bpy, no timers. Leaves the text (or None) for the pump.
        text = None
        try:
            data = fetch(urls[0], limit=_MAX_SVG_BYTES)
            text = data.decode("utf-8")
            head = text.lstrip()[:4096].lower()
            if not (head.startswith("<svg") or (head.startswith("<?xml") and "<svg" in head)):
                raise ValueError("Result is not an SVG document")
        except Exception as exc:  # noqa: BLE001 — the preview card still stands
            logger.warning("[ImageTasks] SVG download failed: %s", exc)
        finally:
            box["text"] = text
            box["done"] = True

    def attach():
        # Main thread: registered here, polls until the worker is done.
        if not box.get("done"):
            return 0.5
        target = bpy.data.images.get(image_name)
        if target is not None and box.get("text"):
            target[SVG_PROP] = box["text"]
        return None

    threading.Thread(target=fetch, name="mixar-svg-fetch", daemon=True).start()
    bpy.app.timers.register(attach, first_interval=0.5)


def selected_svg_image(scene):
    item = selected_still(scene)
    image = getattr(item, "image", None)
    return image if image is not None and SVG_PROP in image else None


class MIXIE_OT_moodboard_save_svg(Operator, ExportHelper):
    """Save the selected Vectorize result as an SVG file"""

    bl_idname = "mixie.moodboard_save_svg"
    bl_label = "Save SVG"
    bl_options = {'REGISTER'}

    filename_ext = ".svg"
    filter_glob: StringProperty(default="*.svg", options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return selected_svg_image(context.scene) is not None

    def execute(self, context):
        image = selected_svg_image(context.scene)
        if image is None:
            self.report({'WARNING'}, rpt_("Select a Vectorize result first"))
            return {'CANCELLED'}
        try:
            with open(self.filepath, "w", encoding="utf-8") as handle:
                handle.write(str(image[SVG_PROP]))
        except OSError as exc:
            self.report({'ERROR'}, rpt_("Couldn't save the SVG: {error}").format(error=exc))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_("SVG saved"))
        return {'FINISHED'}


classes = (MIXIE_OT_moodboard_save_svg,)
