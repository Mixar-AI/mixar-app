# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run an image model's task on the selected moodboard still.

Remove Background, Cut Out, Split into Layers, Upscale, Depth / Normal Map,
Vectorize and Edit Masked Area are one operator: each action names a backend
``image_gen`` task and is offered only while a catalog model publishes it
(``image_tasks``). Results arrive as new cards through the normal image queue.
"""

import base64

import bpy
from bpy.props import EnumProperty, StringProperty
from bpy.types import Operator

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import iface_, n_, rpt_

from ...core.image_tasks import ACTIONS, SERVICE_KEY, build_payload, task_models
from ...core.media_utils import is_still_item

logger = get_logger(__name__)

_ACTION_ITEMS = [(a.key, a.label, a.description, a.icon, i) for i, a in enumerate(ACTIONS.values())]


def _catalog_models():
    try:
        from mixar.bootstrap.generation_catalog_cache import get_models

        return get_models(SERVICE_KEY) or []
    except Exception as exc:  # noqa: BLE001 — no catalog means no tools
        logger.debug("[ImageTasks] catalog lookup failed: %s", exc)
        return []


def available_task_models():
    """``{task: model slug}`` for the current catalog."""
    return task_models(_catalog_models())


def result_base_name(source_name: str, suffix: str) -> str:
    """``apple.png`` + ``cutout`` → ``apple_cutout`` (Blender dedups repeats)."""
    stem = source_name.rsplit(".", 1)[0] if "." in source_name else source_name
    return f"{stem}_{suffix}"[:60]


def selected_still(scene):
    """The one selected still on the board, or None."""
    items = [
        item for item in getattr(scene, "mixie_moodboard_images", ())
        if getattr(item, "selected", False) and is_still_item(item)
    ]
    return items[0] if len(items) == 1 else None


def active_mask_image(item):
    """The active segment's mask image on *item*, or None."""
    segments = getattr(item, "segments", None)
    if not segments:
        return None
    index = getattr(item, "active_segment_index", 0)
    segment = segments[index] if 0 <= index < len(segments) else segments[-1]
    return getattr(segment, "mask_image", None)


class MIXIE_OT_moodboard_image_task(Operator):
    """Run an image tool on the selected image"""

    bl_idname = "mixie.moodboard_image_task"
    bl_label = "Image Tool"
    bl_options = {'REGISTER'}

    action: EnumProperty(name="Action", items=_ACTION_ITEMS)
    prompt: StringProperty(
        name="Describe",
        description="What to cut out, which elements to split, or what the masked area should become",
        default="",
    )

    @classmethod
    def description(cls, context, properties):
        action = ACTIONS.get(properties.action)
        return action.description if action else cls.__doc__

    @classmethod
    def poll(cls, context):
        return selected_still(context.scene) is not None

    def invoke(self, context, event):
        action = ACTIONS[self.action]
        if action.prompt:
            return context.window_manager.invoke_props_dialog(
                self, title=iface_(action.label).rstrip("…"), confirm_text=iface_("Run"),
            )
        return self.execute(context)

    def draw(self, context):
        action = ACTIONS[self.action]
        placeholder = {
            "segment": n_("e.g. the red chair"),
            "layers": n_("Optional: which elements to separate"),
            "svg": n_("Optional: how the vector version should look"),
            "inpaint": n_("e.g. a blue ceramic mug"),
        }.get(action.task, "")
        self.layout.prop(self, "prompt", text="", placeholder=iface_(placeholder))

    def execute(self, context):
        action = ACTIONS[self.action]
        item = selected_still(context.scene)
        if item is None or item.image is None:
            self.report({'WARNING'}, rpt_("Select one image first"))
            return {'CANCELLED'}
        model = available_task_models().get(action.task)
        if not model:
            self.report({'WARNING'}, rpt_("No image model offers this tool right now"))
            return {'CANCELLED'}
        try:
            payload = self._payload(action, item)
        except ValueError as exc:
            self.report({'WARNING'}, rpt_(str(exc)))
            return {'CANCELLED'}
        if self._enqueue(context, action, model, item, payload) is None:
            self.report({'INFO'}, rpt_("This is already running"))
            return {'CANCELLED'}
        return {'FINISHED'}

    def _payload(self, action, item):
        from mixar.modules.common.utils.image_utils import compress_for_service, image_to_png_bytes

        source = base64.b64encode(compress_for_service(item.image, "imagegen")).decode()
        mask_b64 = None
        if action.needs_mask:
            mask = active_mask_image(item)
            if mask is not None:
                mask_b64 = base64.b64encode(image_to_png_bytes(mask)).decode()
        return build_payload(action, source, prompt=self.prompt, mask_b64=mask_b64)

    def _enqueue(self, context, action, model, item, payload):
        from mixar.modules.common.job_queue import enqueue_generation
        from mixar.modules.common.job_queue.constants import FEATURE_IMAGEGEN

        from .image_svg_ops import keep_svg_hook

        title = iface_(action.label).rstrip("…")
        return enqueue_generation(
            kind="image",
            feature_key=FEATURE_IMAGEGEN,
            job_type=SERVICE_KEY,
            model=model,
            payload=payload,
            label=f"ImageTask:{action.key}:{item.image.name}:{self.prompt[:24]}",
            display_label=f"{title}: {item.image.name}"[:40],
            origin_capability_key="image_gen",
            fail_message=n_("Image tool failed"),
            name_prefix=action.name_prefix,
            # Otherwise the server's file name wins and every result reads
            # "generated_image_…"; this names it after its source and action.
            base_name=result_base_name(item.image.name, action.name_prefix),
            prompt_text=payload.get("prompt", ""),
            undo_message=f"Image Tool: {action.key}",
            scene_flag="mixie_imagegen_is_generating",
            on_images_added=keep_svg_hook if action.task == "svg" else None,
        )


classes = (MIXIE_OT_moodboard_image_task,)
