# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure helpers for cutting an object out with an image model's ``segment`` task.

The mask tools (Magic Select, Box, Lasso) used to call a GPU SAM service. They
now send the image and a copy of it marked in red where the user clicked, boxed
or lassoed to a catalog ``image_gen`` model that offers the ``segment`` task,
and turn the transparent cut-out it returns into the binary mask every
segment consumer already reads. Nothing here touches ``bpy`` so it runs on a
worker thread and is unit-tested outside Blender.
"""

import base64
import io
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFilter

SEGMENT_TASK = "segment"
SERVICE_KEY = "image_gen"
ROLE_SOURCE = "source_image"
ROLE_MARKER = "selection_marker"

# Pixels the model left almost transparent are not part of the object.
ALPHA_FLOOR = 16
MARK_COLOR = (255, 0, 0)


def model_offers_task(model: Optional[Mapping], task: str) -> bool:
    """Whether a catalog model publishes *task* in ``image_tasks``."""
    if not model or model.get("enabled") is False:
        return False
    tasks = model.get("image_tasks")
    return isinstance(tasks, (list, tuple)) and task in tasks


def pick_task_model(models: Iterable[Mapping], task: str) -> str:
    """Slug of the catalog model to run *task* on ("" when none offers it).

    The service default wins when it offers the task, then catalog order.
    """
    offering = [m for m in models or () if model_offers_task(m, task)]
    for model in offering:
        if model.get("is_default"):
            return str(model.get("slug") or "")
    return str(offering[0].get("slug") or "") if offering else ""


def _open_rgb(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image.convert("RGB")


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def image_size(data: bytes) -> Tuple[int, int]:
    """Pixel size of an encoded image (the mask is returned at this size)."""
    with Image.open(io.BytesIO(data)) as image:
        return image.size


def _stroke(size: Tuple[int, int]) -> int:
    return max(3, round(max(size) * 0.006))


def draw_marker(
    source: bytes,
    *,
    box: Optional[Mapping[str, float]] = None,
    points: Optional[Sequence[Mapping[str, float]]] = None,
    mask: Optional[bytes] = None,
) -> bytes:
    """The source image with the user's selection drawn on it in red.

    Coordinates are normalized with y = 0 at the TOP (the mask tools' wire
    format): ``box`` has ``x_min``/``y_min``/``x_max``/``y_max``; each point has
    ``x``/``y`` and ``label`` (1 include, 0 exclude: only includes are drawn).
    ``mask`` is a lasso mask PNG, white = selected, of any size.
    """
    image = _open_rgb(source)
    width, height = image.size
    stroke = _stroke(image.size)
    draw = ImageDraw.Draw(image)
    if box:
        draw.rectangle(
            (
                round(float(box["x_min"]) * width),
                round(float(box["y_min"]) * height),
                round(float(box["x_max"]) * width),
                round(float(box["y_max"]) * height),
            ),
            outline=MARK_COLOR,
            width=stroke,
        )
    for point in points or ():
        if int(point.get("label", 1)) != 1:
            continue
        x = float(point["x"]) * width
        y = float(point["y"]) * height
        radius = stroke * 3
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=MARK_COLOR)
    if mask:
        selected = Image.open(io.BytesIO(mask)).convert("L").resize(
            image.size, Image.NEAREST
        ).point(lambda v: 255 if v > 127 else 0)
        tint = Image.new("RGB", image.size, MARK_COLOR)
        image = Image.composite(Image.blend(image, tint, 0.45), image, selected)
        edge = selected.filter(ImageFilter.FIND_EDGES).filter(
            ImageFilter.MaxFilter(stroke | 1)
        )
        image.paste(MARK_COLOR, mask=edge)
    return _png(image)


def segment_prompt(label: str = "") -> str:
    """What to cut out: the user's words; empty lets the marker decide."""
    return " ".join(str(label or "").split())


def segment_payload(source: bytes, marker: bytes, prompt: str = "") -> Dict[str, Any]:
    """The ``image_gen`` job payload for one marked cut-out."""
    return {
        "prompt": segment_prompt(prompt),
        "params": {"task": SEGMENT_TASK},
        "reference_images_b64": [
            base64.b64encode(source).decode("ascii"),
            base64.b64encode(marker).decode("ascii"),
        ],
        "reference_image_roles": [ROLE_SOURCE, ROLE_MARKER],
    }


def cutout_to_mask(cutout: bytes, size: Tuple[int, int]) -> bytes:
    """A binary mask PNG (white = object) at *size* from an RGBA cut-out.

    Raises ``ValueError`` when the cut-out holds no object, so the tools can
    say "No object found here" instead of adding an empty segment.
    """
    image = Image.open(io.BytesIO(cutout))
    image.load()
    if "A" not in image.getbands():
        raise ValueError("The model returned no transparency: empty mask")
    alpha = image.getchannel("A")
    if alpha.size != tuple(size):
        alpha = alpha.resize(tuple(size), Image.BILINEAR)
    mask = alpha.point(lambda v: 255 if v >= ALPHA_FLOOR else 0)
    if mask.getextrema()[1] == 0:
        raise ValueError("No object in the selection: empty mask")
    return _png(mask)


def result_image_urls(status_payload: Mapping[str, Any]) -> List[str]:
    """Image URLs of a finished job status payload (any envelope depth)."""
    data: Any = status_payload
    for _ in range(4):
        if isinstance(data, Mapping) and "images" not in data:
            data = data.get("result") or data.get("data") or {}
    urls = []
    for item in (data or {}).get("images", []) if isinstance(data, Mapping) else []:
        if isinstance(item, Mapping) and item.get("url"):
            urls.append(str(item["url"]))
        elif isinstance(item, str):
            urls.append(item)
    return urls
