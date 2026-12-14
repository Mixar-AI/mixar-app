# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate Image node purposes: what one run asks the image model to do.

``generate`` is ordinary text-to-image (with optional references). Every
other purpose is a backend ``image_gen`` task (``params.task``): splitting
into layers, cutting out, upscaling and so on. A purpose is offered only when
the node's selected catalog model lists its task in ``image_tasks``; the
client never names a vendor or model. The backend owns each task's prompt,
input roles and billing (mixar-backend ``image_generation/image_tasks.py``);
this module only says which inputs the node needs and shapes the payload.
Pure, so it is unit-tested outside Blender.
"""

from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Sequence

from mixar.modules.common.i18n import n_

GENERATE = "generate"
MASK_SOCKET_ID = "edit_mask"


@dataclass(frozen=True)
class Purpose:
    key: str               # the backend task name
    label: str
    description: str
    icon: str
    prompt: str            # "required" | "optional" | "forbidden"
    placeholder: str = ""
    min_images: int = 1
    max_images: Optional[int] = 1  # None: the model's reference limit
    needs_mask: bool = False
    roles: Optional[Sequence[str]] = ("source_image",)


# Dropdown order. Labels match the Image Tools menu so both read the same.
PURPOSES: Dict[str, Purpose] = {p.key: p for p in (
    Purpose(GENERATE, n_("Generate"), n_("Create a new image from the prompt"),
            'IMAGE_DATA', "required", n_("Describe your idea…"),
            min_images=0, max_images=None, roles=None),
    Purpose("layers", n_("Split into Layers"),
            n_("Separate the background and each element into full-size layers"),
            'RENDERLAYERS', "optional", n_("Optional: which elements to separate")),
    Purpose("segment", n_("Cut Out"),
            n_("Cut out what you describe onto a transparent background"),
            'SELECT_SUBTRACT', "required", n_("What to cut out, e.g. the red chair")),
    Purpose("remove_background", n_("Remove Background"),
            n_("Cut the subject out onto a transparent background"),
            'IMAGE_RGB_ALPHA', "optional", n_("Optional: which subject to keep")),
    Purpose("inpaint", n_("Edit Masked Area"),
            n_("Change only the white area of the connected mask and keep every other pixel"),
            'BRUSH_DATA', "required", n_("What the masked area should become"),
            needs_mask=True, roles=("base_image", "edit_mask")),
    Purpose("upscale", n_("Upscale"),
            n_("Upscale without changing the content, at the chosen resolution"),
            'FULLSCREEN_ENTER', "forbidden", max_images=14, roles=None),
    Purpose("svg", n_("Vectorize to SVG"),
            n_("Redraw as a layered SVG with editable text"),
            'CURVE_BEZCURVE', "optional", n_("Optional: how the vector version should look"),
            min_images=0, max_images=None, roles=None),
    Purpose("depth", n_("Depth Map"),
            n_("A depth map aligned to the image"),
            'MOD_DISPLACE', "optional", n_("Optional: what to focus on")),
    Purpose("normals", n_("Normal Map"),
            n_("A camera-space normal map aligned to the image"),
            'NORMALS_FACE', "optional", n_("Optional: what to focus on")),
    Purpose("instance_segmentation", n_("Instance Segmentation"),
            n_("Each object in its own flat colour, everything else black"),
            'MOD_EXPLODE', "optional", n_("Optional: which objects, e.g. each person")),
)}

# A model's catalog may list tasks this app does not know yet; they are not
# offered until the app learns them (a newer client).
VECTORIZE_DEFAULT_PROMPT = (
    "Redraw this image as a clean, layered vector illustration that keeps its "
    "composition, shapes and colours."
)


def offered_purposes(model: Optional[Mapping]) -> List[str]:
    """``generate`` plus every known task *model* offers, in dropdown order."""
    tasks = set((model or {}).get("image_tasks") or ())
    return [key for key in PURPOSES if key == GENERATE or key in tasks]


def resolve_purpose(saved: str, model: Optional[Mapping]) -> str:
    """The saved purpose if the model still offers it, else ``generate``."""
    return saved if saved in offered_purposes(model) else GENERATE


def mask_socket() -> dict:
    """The extra input Edit Masked Area adds (an IMAGE, white = may change)."""
    return {
        "id": MASK_SOCKET_ID,
        "label": "Mask",
        "accepted_types": ["IMAGE"],
        "required": True,
        "group_id": MASK_SOCKET_ID,
        "repeatable": False,
    }


def apply_purpose_inputs(contract: dict, purpose: str) -> dict:
    """Add the mask socket to *contract* when *purpose* needs one.

    Every other purpose reuses the model's own image sockets, so switching
    purpose never strands the user's links; the run checks the count.
    """
    spec = PURPOSES.get(purpose)
    if spec is None or not spec.needs_mask:
        return contract
    sockets = contract.setdefault("sockets", [])
    if not any(socket.get("id") == MASK_SOCKET_ID for socket in sockets):
        sockets.append(mask_socket())
        limits = contract.setdefault("limits", {})
        limits["IMAGE"] = int(limits.get("IMAGE", 0) or 0) + 1
    return contract


def build_purpose_payload(
    purpose: str,
    *,
    prompt: str,
    params: Mapping,
    images_b64: Sequence[str],
    mask_b64: Optional[str] = None,
    max_reference_images: Optional[int] = None,
) -> dict:
    """The ``image_gen`` payload for one non-generate purpose.

    Raises ``ValueError`` with a user-facing message when the node's inputs
    do not fit the purpose, before anything is queued or charged.
    """
    spec = PURPOSES[purpose]
    text = " ".join(str(prompt or "").split())
    if spec.prompt == "required" and not text:
        raise ValueError(n_("Describe what you want first"))
    if purpose == "svg" and not text:
        text = VECTORIZE_DEFAULT_PROMPT
    if spec.prompt == "forbidden":
        text = ""
    images = list(images_b64)
    limit = spec.max_images if spec.max_images is not None else max_reference_images
    if len(images) < spec.min_images:
        raise ValueError(n_("Connect an image to this node first"))
    if limit is not None and len(images) > limit:
        raise ValueError(
            n_("This purpose takes one image: connect only the image to work on")
            if limit == 1 else n_("Too many images are connected for this purpose")
        )
    if spec.needs_mask and not mask_b64:
        raise ValueError(n_("Connect a mask to the Mask input (white = the area to change)"))

    payload = {"prompt": text, "params": {**dict(params), "task": purpose}}
    references = images + ([mask_b64] if spec.needs_mask else [])
    if references:
        payload["reference_images_b64"] = references
        if spec.roles is not None:
            payload["reference_image_roles"] = list(spec.roles)
    return payload


def purpose_items(keys: Iterable[str]) -> list:
    """``EnumProperty`` items for *keys* (labels are translated by Blender)."""
    items = []
    for index, key in enumerate(keys):
        spec = PURPOSES[key]
        items.append((key, spec.label, spec.description, spec.icon, index))
    return items
