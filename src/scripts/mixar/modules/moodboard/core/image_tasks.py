# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Moodboard image tools that run an image model's tasks on one still.

Each action names a backend ``image_gen`` task (``params.task``) and is offered
only when a catalog model publishes that task in ``image_tasks``: the client
never assumes a vendor or a model. The backend owns the prompts, roles and
pricing; this module only shapes the payload. Pure, so it is unit-tested.
"""

from dataclasses import dataclass
from typing import Dict, Iterable, Mapping, Optional

from mixar.modules.common.i18n import n_

from .model_segment import model_offers_task, pick_task_model

SERVICE_KEY = "image_gen"


@dataclass(frozen=True)
class ImageAction:
    """One menu action: its task, fixed params and how it asks for input."""

    key: str
    task: str
    label: str
    icon: str
    description: str
    resolution: str = ""
    prompt: str = ""          # "" none, "optional" or "required"
    needs_mask: bool = False
    name_prefix: str = "image"


ACTIONS: Dict[str, ImageAction] = {a.key: a for a in (
    ImageAction("REMOVE_BACKGROUND", "remove_background", n_("Remove Background"), "IMAGE_RGB_ALPHA",
                n_("Cut the subject out onto a transparent background"), name_prefix="cutout"),
    ImageAction("CUT_OUT", "segment", n_("Cut Out…"), "SELECT_SUBTRACT",
                n_("Cut out what you describe onto a transparent background"),
                prompt="required", name_prefix="cutout"),
    ImageAction("LAYERS", "layers", n_("Split into Layers"), "RENDERLAYERS",
                n_("Separate the background and each element into full-size layers"),
                prompt="optional", name_prefix="layer"),
    ImageAction("UPSCALE_2K", "upscale", n_("Upscale to 2K"), "FULLSCREEN_ENTER",
                n_("Upscale without changing the content"), resolution="2K", name_prefix="upscaled"),
    ImageAction("UPSCALE_4K", "upscale", n_("Upscale to 4K"), "FULLSCREEN_ENTER",
                n_("Upscale without changing the content"), resolution="4K", name_prefix="upscaled"),
    ImageAction("UPSCALE_8K", "upscale", n_("Upscale to 8K"), "FULLSCREEN_ENTER",
                n_("Upscale without changing the content (costs more)"), resolution="8K",
                name_prefix="upscaled"),
    ImageAction("DEPTH", "depth", n_("Depth Map"), "MOD_DISPLACE",
                n_("A grayscale depth map aligned to the image (near is white)"), name_prefix="depth"),
    ImageAction("NORMALS", "normals", n_("Normal Map"), "NORMALS_FACE",
                n_("A tangent-space normal map aligned to the image"), name_prefix="normal"),
    ImageAction("VECTORIZE", "svg", n_("Vectorize to SVG…"), "CURVE_BEZCURVE",
                n_("Redraw the image as a layered SVG you can save"), prompt="optional",
                name_prefix="vector"),
    ImageAction("EDIT_MASK", "inpaint", n_("Edit Masked Area…"), "BRUSH_DATA",
                n_("Change only the active mask's area and keep every other pixel"),
                prompt="required", needs_mask=True, name_prefix="edit"),
)}

VECTORIZE_DEFAULT_PROMPT = (
    "Redraw this image as a clean, layered vector illustration that keeps its "
    "composition, shapes and colours."
)


def task_models(models: Iterable[Mapping]) -> Dict[str, str]:
    """``{task: model slug}`` for every task some catalog model offers."""
    models = list(models or ())
    tasks = {task for m in models for task in (m.get("image_tasks") or ())}
    return {task: slug for task in tasks if (slug := pick_task_model(models, task))}


def action_available(action: ImageAction, models: Iterable[Mapping]) -> bool:
    return any(model_offers_task(m, action.task) for m in models or ())


def build_payload(
    action: ImageAction,
    source_b64: str,
    *,
    prompt: str = "",
    mask_b64: Optional[str] = None,
) -> dict:
    """The ``image_gen`` payload for *action* on one source image.

    Raises ``ValueError`` (user-facing) when a required input is missing.
    """
    text = " ".join(str(prompt or "").split())
    if action.prompt == "required" and not text:
        raise ValueError(n_("Describe what you want first"))
    if action.task == "svg" and not text:
        text = VECTORIZE_DEFAULT_PROMPT
    params = {"task": action.task}
    if action.resolution:
        params["resolution"] = action.resolution
    payload = {"prompt": "" if action.task == "upscale" else text, "params": params}
    if action.needs_mask:
        if not mask_b64:
            raise ValueError(n_("Make a mask on this image first (Magic Select, Box or Lasso)"))
        payload["reference_images_b64"] = [source_b64, mask_b64]
        payload["reference_image_roles"] = ["base_image", "edit_mask"]
    elif action.task in {"upscale", "svg"}:
        payload["reference_images_b64"] = [source_b64]
    else:
        payload["reference_images_b64"] = [source_b64]
        payload["reference_image_roles"] = ["source_image"]
    return payload
