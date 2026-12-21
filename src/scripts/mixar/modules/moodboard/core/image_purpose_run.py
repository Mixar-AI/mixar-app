# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a Generate Image node: plain Generate, or one of its model's purposes.

Generate keeps the node's existing runner. Any other purpose sends the
backend ``image_gen`` task of that name with the connected image(s) (and, for
Edit Masked Area, the image on the Mask input); the backend supplies the task
prompt. Results land exactly like a generation: one result embeds in the
card, several (a layer split) each become a card linked from it, in the
order the model returned them (background first for layers).
"""

import base64

from mixar.modules.common.i18n import iface_, n_, rpt_

from .image_purpose import GENERATE, MASK_SOCKET_ID, PURPOSES, build_purpose_payload
from .image_purpose_node import node_purpose

_NAME_PREFIX = {
    "layers": "layer", "segment": "cutout", "remove_background": "cutout",
    "inpaint": "edit", "upscale": "upscaled", "svg": "vector", "depth": "depth",
    "normals": "normal", "instance_segmentation": "segments",
}


def run_image_node(context, node, operator, run_generate):
    """``(job, params)`` for an IMAGE_GEN node, whatever its purpose."""
    from mixar.bootstrap.generation_catalog_cache import get_model
    from mixar.modules.common.generation_params import resolve_model_slug, resolve_service_key

    from .node_schema import node_model_slug, node_service_key

    service_key = resolve_service_key("image_gen", node_service_key(node))
    model = resolve_model_slug(service_key, node_model_slug(node)) if service_key else ""
    model_spec = get_model(service_key, model) if model else None
    purpose = node_purpose(node, model_spec)
    if purpose == GENERATE:
        return run_generate(context, node, operator)
    return _run_purpose(context, node, purpose, service_key, model, model_spec or {})


def _inputs(scene, node):
    """``(images, mask)``: stills on the image sockets, the Mask input's still."""
    from .media_utils import is_still_item
    from .node_graph import input_media_links

    images, mask = [], None
    for link, item in input_media_links(scene, node):
        if not is_still_item(item) or item.image is None:
            continue
        if link.to_socket == MASK_SOCKET_ID:
            mask = item
        else:
            images.append(item)
    return images, mask


def _run_purpose(context, node, purpose, service_key, model, model_spec):
    from mixar.modules.common.job_queue import enqueue_generation
    from mixar.modules.common.job_queue.constants import FEATURE_IMAGEGEN
    from mixar.modules.common.utils.image_utils import compress_for_service, image_to_png_bytes

    from .node_execution import _result_hook
    from .node_job_bridge import ensure_graph_listener
    from .node_run_helpers import label_image_name
    from .node_schema import collect_node_params

    if service_key != "image_gen" or not model:
        raise ValueError(rpt_("No enabled image model is available"))
    spec = PURPOSES[purpose]
    images, mask = _inputs(context.scene, node)
    images_b64 = [
        base64.b64encode(compress_for_service(item.image, "imagegen")).decode()
        for item in images
    ]
    # Lossless: a lossy mask would leave grey edges the edit treats as "maybe".
    mask_b64 = (base64.b64encode(image_to_png_bytes(mask.image)).decode()
                if spec.needs_mask and mask is not None else None)
    params = collect_node_params(node)
    try:
        payload = build_purpose_payload(
            purpose,
            prompt=node.prompt,
            params=params,
            images_b64=images_b64,
            mask_b64=mask_b64,
            max_reference_images=int(model_spec.get("max_reference_images") or 0) or None,
        )
    except ValueError as exc:
        raise ValueError(rpt_(str(exc))) from None
    name = label_image_name(node)
    if name:
        payload["image_name"] = name

    on_images_added = None
    if purpose == "svg":
        from ..ui.operators.image_svg_ops import keep_svg_hook

        on_images_added = keep_svg_hook
    title = iface_(spec.label)
    source = images[0].image.name if images else (payload["prompt"][:24])
    ensure_graph_listener(FEATURE_IMAGEGEN)
    job = enqueue_generation(
        kind="image",
        feature_key=FEATURE_IMAGEGEN,
        job_type=service_key,
        model=model,
        payload=payload,
        label=f"ImageNode:{node.node_id[:8]}:{purpose}:{payload['prompt'][:24]}",
        display_label=f"{title}: {source}"[:40],
        origin_capability_key="image_gen",
        graph_node_id=node.node_id,
        fail_message=n_("Image generation failed"),
        name_prefix=_NAME_PREFIX.get(purpose, "image"),
        prompt_text=payload["prompt"],
        undo_message=f"Image Node: {purpose}",
        scene_flag="mixie_imagegen_is_generating",
        on_imported=_result_hook(context.scene.name, node.node_id, 'IMAGE'),
        on_images_added=on_images_added,
    )
    return job, payload["params"]
