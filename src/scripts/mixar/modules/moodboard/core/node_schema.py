# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Project backend catalog schemas into persistent, reusable canvas blocks."""

from __future__ import annotations

import json
import logging

from mixar.modules.common.generation_params.core.bounds import catalog_int, rna_int
from mixar.modules.common.generation_params.core.multi_select import (
    default_values,
    selected_values,
    spec_choices,
    sync_choice_rows,
)
from mixar.modules.common.i18n import iface_, n_

from ..constants import (
    GRAPH_LABEL_MAXLEN,
    GRAPH_SOCKET_ID_MAXLEN,
    GRAPH_WIDGET_MAXLEN,
)
from .assemble_schema import reset_assemble_parameters, sync_assemble_schema
from .node_client_params import injected_parameters

logger = logging.getLogger(__name__)


def _clamp(value, limit: int) -> str:
    """Bound a catalog-published string before it reaches saved RNA.

    ``maxlen`` already truncates on assignment; doing it here too keeps the
    socket ids we *generate* from silently colliding after truncation.
    """
    return str(value or "")[:limit]


_OUTPUT_TYPES = {
    'IMAGE_GEN': 'IMAGE',
    'VIDEO_GEN': 'VIDEO',
    'MODEL_3D': 'MESH',
    'MASK_DETAIL': 'IMAGE',
    # Mesh -> mesh continuations all output a 3D mesh.
    'PBR_GEN': 'MESH',
    'RETOPOLOGY': 'MESH',
    'MESH_SEGMENT': 'MESH',
    'AUTO_RIG': 'MESH',
    # Video -> video: one connected movie in, an upscaled movie out.
    'VIDEO_UPSCALE': 'VIDEO',
    # Image (or prompt) -> Gaussian splat. SPLAT, not MESH: the + handle must
    # not offer PBR / retopo / segment / rig on a splat world.
    'WORLD_LABS': 'SPLAT',
    'CHARACTER_PARTS': 'MESH',
    'ASSEMBLE': 'MESH',
    # Rigged character in, the SAME character (now animated) out, so a second
    # Animate card or an export can chain off it.
    'ANIMATE': 'MESH',
    # Same mesh, new UVs: chains onward like any other mesh result.
    'UV_UNWRAP': 'MESH',
    # Image -> image: one connected still in, a larger still out.
    'IMAGE_UPSCALE': 'IMAGE',
}

_MESH_FEATURE_CAPABILITY = {
    'PBR_GEN': 'pbr_generation',
    'RETOPOLOGY': 'retopology',
    'MESH_SEGMENT': 'mesh_segmentation',
    'AUTO_RIG': 'animate',
    'ANIMATE': 'animation',
    'UV_UNWRAP': 'uv_unwrapping',
}
# The Smart UV card runs Tripo only; other uv_unwrapping services (Hunyuan UV)
# stay off it even when the catalog lists them.
UV_UNWRAP_SERVICE_KEYS = frozenset({'tripo_uv'})
# The injected single MESH input's id/label; "mesh" unless named here.
_MESH_SOCKET_DEFAULT = ("mesh", n_("Mesh"))
_MESH_SOCKET_NAMES = {'ANIMATE': ("rig", n_("Rigged Character"))}

_CONNECTABLE_TYPES = {
    "image": "IMAGE",
    "video": "VIDEO",
    "mesh": "MESH",
    "model_3d": "MESH",
}
# Client-side ceiling on how many socket records a node mints. Not a C++ limit
# (the canvas walks the `input_sockets` RNA collection dynamically) and not a
# visual one (`visible_input_socket_ids` reveals only the connected slots plus
# one next empty per group). It only has to be roomy enough for the real
# catalog contracts: Generate Video alone declares 30 images + 10 videos.
_MAX_INPUT_SOCKETS = 64
# The Model Gen modes the Generate to 3D card can RUN: its execution is
# image-driven (one frontal still, per-mode compression and prompt placement
# in ``node_execution._run_model_3d``), so a catalog mode outside this set
# (e.g. a text-only one) keeps the template hidden rather than offering a
# node that would refuse at run time. One definition, shared with the run
# path; pinned by ``tests/moodboard/test_template_catalog_sync.py``.
MODEL_3D_SERVICE_KEYS = frozenset({'model_3d', 'image_to_3d', 'hunyuan_rapid'})
# Mesh-only operations take no text guidance (Retopology, Mesh Segmentation and
# Auto Rig act purely on geometry), so their nodes hide the prompt field. PBR
# keeps it — Tripo texturing accepts a texture prompt.
_PROMPTLESS_ACTION_TYPES = frozenset(
    {'RETOPOLOGY', 'MESH_SEGMENT', 'AUTO_RIG', 'CHARACTER_PARTS', 'ASSEMBLE', 'ANIMATE',
     'UV_UNWRAP', 'IMAGE_UPSCALE'})
# PBR texturing accepts a single style/reference image OR exactly four
# turnaround views, so the node offers up to four optional image sockets.
_PBR_MAX_IMAGE_REFS = 4


def output_type_for_action(action_type: str) -> str:
    return _OUTPUT_TYPES.get(action_type, 'IMAGE')


def services_for_action(action_type: str, services) -> list:
    """Keep only catalog services executable by this canvas node type."""
    if action_type == 'CHARACTER_PARTS':
        return [service for service in services if service.get("key") == 'scene_gen']
    if action_type == 'UV_UNWRAP':
        return [service for service in services
                if service.get("key") in UV_UNWRAP_SERVICE_KEYS]
    if action_type == 'MASK_DETAIL':
        # Component-detail generation runs on the plain image_gen service.
        return [service for service in services if service.get("key") == 'image_gen']
    if action_type == 'MESH_SEGMENT':
        # The mesh node imports segmented part meshes (Part decomposition).
        return [service for service in services if service.get("key") == 'hunyuan_part']
    if action_type == 'IMAGE_UPSCALE':
        return [service for service in services if service.get("key") == 'image_upscale']
    if action_type != 'MODEL_3D':
        return [] if action_type == 'ASSEMBLE' else list(services)  # ASSEMBLE is local
    return [
        service for service in services
        if service.get("key") in MODEL_3D_SERVICE_KEYS
    ]


def _capability_for_action(action_type: str) -> str:
    """Local capability map (kept inline to avoid a UI-layer import cycle)."""
    if action_type == 'ASSEMBLE':
        return None
    if action_type == 'VIDEO_GEN':
        return "video_gen"
    if action_type == 'VIDEO_UPSCALE':
        return "video_upscale"
    if action_type == 'IMAGE_UPSCALE':
        return "image_upscale"
    if action_type == 'WORLD_LABS':
        return "world_labs"
    if action_type == 'CHARACTER_PARTS':
        return "character_parts"
    if action_type == 'MODEL_3D':
        return "model_gen"
    if action_type in _MESH_FEATURE_CAPABILITY:
        return _MESH_FEATURE_CAPABILITY[action_type]
    return "image_gen"


def visible_input_socket_ids(sockets, occupied: set[str]) -> set[str]:
    """Resolve the live socket surface from a bounded backend contract."""
    visible = set()
    open_groups = set()
    for socket in sockets:
        socket_id = socket.socket_id
        if not socket.repeatable or socket_id in occupied:
            visible.add(socket_id)
            continue
        group_id = socket.group_id or socket_id.partition(":")[0]
        if group_id not in open_groups:
            visible.add(socket_id)
            open_groups.add(group_id)
    return visible


def _positive_int(value) -> int | None:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def _allocate_socket_budget(wanted: list[int], budget: int) -> list[int]:
    """Share ``budget`` slots across groups round-robin, never starving one.

    Handing the budget out in declaration order lets a large first group take
    everything and leave later ones with a couple of sockets (or none), which
    silently caps an input far below what the backend accepts.
    """
    granted = [0] * len(wanted)
    remaining = budget
    while remaining > 0:
        progressed = False
        for index, want in enumerate(wanted):
            if remaining <= 0:
                break
            if granted[index] >= want:
                continue
            granted[index] += 1
            remaining -= 1
            progressed = True
        if not progressed:
            break
    return granted


def build_input_contract(service: dict, model: dict) -> dict:
    """Normalize backend input metadata into bounded, progressive sockets.

    A model may override its service contract. Repeatable image inputs can use
    the model's ``max_reference_images`` when the service omits ``max_count``.
    Invalid repeatable inputs fail closed instead of receiving a client limit.
    Slot groups are retained up to that limit, but the canvas reveals only the
    connected slots and one next empty slot.
    """
    raw_spec = model.get("input_spec") or service.get("input_spec") or {}
    raw_inputs = raw_spec.get("inputs")
    if not isinstance(raw_inputs, list):
        return {"sockets": [], "limits": {}}

    single_inputs = []
    multiple_inputs = []
    limits = {}
    seen_names = set()
    for raw in raw_inputs:
        if not isinstance(raw, dict):
            continue
        accepted = _CONNECTABLE_TYPES.get(str(raw.get("kind") or "").lower())
        name = str(raw.get("name") or raw.get("kind") or "").strip()
        # Socket ids are saved RNA read by C++ into a bounded buffer, and a
        # repeatable id appends ":<index>". Reserve room for that suffix, then
        # reject a name that collides with an earlier one after truncation
        # rather than minting two sockets that share an id.
        name = name[: GRAPH_SOCKET_ID_MAXLEN - 4]
        if not accepted or not name or name in seen_names:
            continue
        seen_names.add(name)
        required = bool(raw.get("required", False))
        if not raw.get("multiple"):
            single_inputs.append((name, accepted, required))
            continue
        maximum = _positive_int(raw.get("max_count"))
        if maximum is None and accepted == "IMAGE":
            maximum = _positive_int(model.get("max_reference_images"))
        if maximum is None:
            continue
        maximum = min(maximum, _MAX_INPUT_SOCKETS)
        multiple_inputs.append((name, accepted, required, maximum))

    total_limit = _positive_int(raw_spec.get("max_materials"))
    sockets = []
    for name, accepted, required in single_inputs:
        sockets.append({
            "id": name,
            "label": _clamp(name.replace("_", " ").title(), GRAPH_LABEL_MAXLEN),
            "accepted_types": [accepted],
            "required": required,
            "group_id": name,
            "repeatable": False,
        })

    # Every repeatable input keeps its OWN typed group. A shared budget
    # (``max_materials``) used to collapse them all into one pooled, untyped
    # "Material N" group -- which is how Generate Video came to advertise a
    # single violet socket named "Material 1" when what it actually takes is
    # some images AND some videos, each with its own ceiling. The budget is a
    # limit, not a description of the inputs, so it is expressed as one below
    # instead of flattening them.
    # The budget is SHARED between the groups, not handed to them in order.
    # First-come-first-served let one large group starve every later one:
    # Generate Video declares 30 reference images and then 10 reference videos,
    # so images took 30 of the 32 slots and the node minted just TWO video
    # sockets -- while `limits` still advertised ten, leaving eight videos the
    # user could never connect.
    granted = _allocate_socket_budget(
        [maximum for _, _, _, maximum in multiple_inputs],
        max(_MAX_INPUT_SOCKETS - len(sockets), 0),
    )
    for (name, accepted, required, maximum), allowed in zip(multiple_inputs, granted):
        for index in range(allowed):
            sockets.append({
                "id": f"{name}:{index}",
                "label": _clamp(
                    f"{name.replace('_', ' ').title()} {index + 1}",
                    GRAPH_LABEL_MAXLEN,
                ),
                "accepted_types": [accepted],
                "required": required and index == 0,
                "group_id": name,
                "repeatable": True,
            })

    # The pooled ceiling across every type, on top of the per-type ones already
    # accumulated above. `connect_nodes` and `reconcile_node_links` enforce both
    # -- so a model that takes "4 images, 2 videos, 5 materials total" refuses
    # the 5th image, the 3rd video, and the 6th of any mix.
    # Per-type ceilings are counted off the sockets that EXIST. Deriving them
    # from the catalog maximum instead is what hid the starvation above: the
    # limit said ten videos were welcome and there were only two sockets to put
    # them in, so the node failed silently rather than reporting a full input.
    for socket in sockets:
        accepted = socket["accepted_types"][0]
        limits[accepted] = limits.get(accepted, 0) + 1

    if total_limit and multiple_inputs:
        limits["TOTAL"] = min(total_limit, _MAX_INPUT_SOCKETS)

    return {"sockets": sockets, "limits": limits}


def _choices(spec: dict) -> list[dict]:
    """Published choices: ``choices``, else ``enum`` / an array's ``items.enum``.

    Values keep their catalog type (an integer enum stays an int on the wire);
    the multi-select rows are strings (``spec_choices``), matched by ``str``.
    """
    raw = spec.get("choices")
    if raw is None:
        items = spec.get("items") if isinstance(spec.get("items"), dict) else {}
        raw = items.get("enum") or spec.get("enum") or []
    normalized = []
    for choice in raw if isinstance(raw, list) else []:
        if isinstance(choice, dict):
            value = choice.get("value")
            label = choice.get("label")
        else:
            value = choice
            label = None
        if value is not None:
            normalized.append({"value": value, "label": str(label or value)})
    return normalized


def _parameter_value(parameter):
    kind = parameter.parameter_type
    if kind == 'ARRAY':
        return selected_values(parameter.choices)
    if kind == 'ENUM':
        selected = parameter.value_enum
        try:
            for choice in json.loads(parameter.choices_json):
                if str(choice.get("value")) == selected:
                    return choice.get("value")
        except (TypeError, ValueError):
            pass
        return selected
    if kind == 'BOOLEAN':
        return bool(parameter.value_boolean)
    if kind == 'INTEGER':
        return int(parameter.value_integer)
    if kind == 'FLOAT':
        return float(parameter.value_float)
    return str(parameter.value_string)


def collect_node_params(node) -> dict:
    """Return this node's own values, respecting catalog visibility rules."""
    refresh_node_parameter_visibility(node)
    values = {parameter.name: _parameter_value(parameter) for parameter in node.parameters}
    result = {}
    for parameter in node.parameters:
        if not parameter.visible:
            continue
        result[parameter.name] = values[parameter.name]
    return result


def refresh_node_parameter_visibility(node) -> None:
    """Mirror the shared catalog engine's ``visible_if`` evaluation."""
    values = {parameter.name: _parameter_value(parameter) for parameter in node.parameters}
    for parameter in node.parameters:
        try:
            condition = json.loads(parameter.visible_if_json or "{}")
        except (TypeError, ValueError):
            condition = {}
        parameter.visible = not (
            isinstance(condition, dict)
            and any(
                other not in values or str(values.get(other)) != str(expected)
                for other, expected in condition.items()
            )
        )


# Action nodes match the on-canvas footprint of an image node (700px wide,
# MOODBOARD_IMAGE_BASE_SIZE) so the graph reads as one consistent size.
MASK_DETAIL_NODE_WIDTH = 700.0
MASK_DETAIL_NODE_HEIGHT = 700.0


def refresh_node_height(node) -> None:
    """Keep the media tile independent from its screen-space toolbar."""
    image = getattr(node, "preview_image", None)
    size = getattr(image, "size", ()) if image else ()
    if node.action_type == 'MASK_DETAIL':
        # Fixed card: the control panel sits in the top, the mask/result
        # thumbnail fills the bottom (see the C++ node draw). Square, image-sized.
        node.width = MASK_DETAIL_NODE_WIDTH
        node.height = MASK_DETAIL_NODE_HEIGHT
        return
    if len(size) >= 2 and size[0] > 0 and size[1] > 0:
        aspect = float(size[1]) / float(size[0])
        node.height = max(360.0, min(1400.0, float(node.width) * aspect))
        return
    node.height = 560.0


def _assign_default(parameter, spec: dict, choices: list[dict], old_value):
    value = old_value if old_value is not None else spec.get("default")
    kind = parameter.parameter_type
    try:
        if kind == 'ARRAY':
            sync_choice_rows(
                parameter.choices, spec_choices(spec),
                old_value if old_value is not None else default_values(spec),
            )
        elif kind == 'ENUM':
            valid = [str(choice["value"]) for choice in choices]
            selected = str(value) if value is not None else (valid[0] if valid else "NONE")
            parameter.value_enum = selected if selected in valid else (valid[0] if valid else "NONE")
            chosen = parameter.value_enum
            parameter.value_label = next(
                (
                    str(choice.get("label") or choice.get("value"))
                    for choice in choices
                    if str(choice.get("value")) == chosen
                ),
                chosen,
            )
        elif kind == 'BOOLEAN':
            parameter.value_boolean = bool(value)
        elif kind == 'INTEGER':
            # int() of a non-finite catalog value raises OverflowError and
            # would leave this node on its previous schema.
            parameter.value_integer = rna_int(catalog_int(value))
        elif kind == 'FLOAT':
            parameter.value_float = float(value or 0.0)
        else:
            parameter.value_string = "" if value is None else str(value)
    except (TypeError, ValueError, OverflowError):
        pass


def node_service_key(node) -> str:
    """Resolve this node's service from saved data, not the transient enum.

    ``service_key`` is a dynamic ``EnumProperty`` and therefore ``SKIP_SAVE``:
    Blender persists such a property as an index into whatever the ``items``
    callback returned at save time, so reading it after a catalog reorder — or
    before the 2s-delayed catalog fetch resolves — yields a different service or
    the ``LOADING`` placeholder. ``service_key_id`` is the saved slug.
    """
    stored = str(getattr(node, "service_key_id", "") or "")
    if stored:
        return stored
    live = str(getattr(node, "service_key", "") or "")
    return "" if live in {"LOADING", "ERROR", "NONE"} else live


def node_model_slug(node) -> str:
    """Resolve this node's model slug from saved data. See node_service_key."""
    stored = str(getattr(node, "model_slug", "") or "")
    if stored:
        return stored
    live = str(getattr(node, "model", "") or "")
    return "" if live in {"LOADING", "ERROR", "NONE"} else live


def set_node_selection(node, service_key: str, model_slug: str) -> None:
    """Write both the saved slugs and the dropdowns they back."""
    from ..ui.moodboard_graph_properties import (
        refresh_node_dropdown_labels,
        suppress_enum_mirror,
    )

    node.service_key_id = str(service_key or "")
    node.model_slug = str(model_slug or "")
    suppress_enum_mirror(True)
    try:
        for prop, value in (("service_key", service_key), ("model", model_slug)):
            if not value:
                continue
            try:
                setattr(node, prop, value)
            except (TypeError, ValueError):
                # The catalog has not published this identifier (yet). The
                # saved slug still stands; the dropdown catches up on the next
                # restore pass rather than overwriting it.
                pass
    finally:
        suppress_enum_mirror(False)
    # The suppressed dropdown writes above skip the enum change callbacks, so
    # refresh the cached human labels the C++ overlay shows.
    refresh_node_dropdown_labels(node)


def restore_node_selection(node) -> None:
    """Replay saved slugs into the transient dropdowns after a catalog load."""
    set_node_selection(node, node_service_key(node), node_model_slug(node))


def sync_node_schema(_scene, node) -> None:
    """Rebuild node-local controls from its selected catalog model."""
    if node.action_type == 'ASSEMBLE':
        return sync_assemble_schema(_scene, node)
    service_key = node_service_key(node)
    model_slug = node_model_slug(node)
    try:
        from mixar.bootstrap.generation_catalog_cache import (
            get_model,
            get_service,
            get_services,
        )

        model = get_model(service_key, model_slug) or {}
        service = get_service(service_key) or {}
        capability = _capability_for_action(node.action_type)
        services = services_for_action(
            node.action_type,
            get_services(capability, surface="moodboard"),
        )
        node.show_mode = len(services) > 1
    except Exception:
        model = {}
        service = {}
    # Prompt visibility depends only on the node type, not the catalog, so set it
    # regardless of whether the catalog lookup above succeeded.
    node.show_prompt = node.action_type not in _PROMPTLESS_ACTION_TYPES
    input_contract = build_input_contract(service, model)
    # Mesh-feature nodes take a 3D mesh from a connected 3D node. The backend
    # services export the mesh client-side (no connectable input in their
    # catalog spec), so inject a single MESH input socket for the connection.
    if node.action_type in _MESH_FEATURE_CAPABILITY and not any(
        "MESH" in socket.get("accepted_types", ())
        for socket in input_contract["sockets"]
    ):
        socket_id, socket_label = _MESH_SOCKET_NAMES.get(node.action_type, _MESH_SOCKET_DEFAULT)
        input_contract["sockets"].insert(
            0,
            {
                "id": socket_id,
                "label": iface_(socket_label),
                "accepted_types": ["MESH"],
                "required": True,
                "group_id": socket_id,
                "repeatable": False,
            },
        )
        # connect_nodes validates against per-type input limits, so the injected
        # socket needs a matching MESH capacity or the connection is rejected.
        limits = input_contract.setdefault("limits", {})
        limits["MESH"] = max(int(limits.get("MESH", 0) or 0), 1)
    # PBR texturing optionally takes reference image(s) in ADDITION to the mesh
    # (a Tripo style/reference image, or four turnaround views). The backend
    # consumes these client-side, so — like the mesh socket — they are not in
    # the catalog input spec and are injected here as an optional, progressive
    # image group.
    if node.action_type == 'PBR_GEN' and not any(
        "IMAGE" in socket.get("accepted_types", ())
        for socket in input_contract["sockets"]
    ):
        for index in range(_PBR_MAX_IMAGE_REFS):
            input_contract["sockets"].append({
                "id": f"reference:{index}",
                "label": iface_("Reference {number}").format(number=index + 1),
                "accepted_types": ["IMAGE"],
                "required": False,
                "group_id": "reference",
                "repeatable": True,
            })
        limits = input_contract.setdefault("limits", {})
        limits["IMAGE"] = max(int(limits.get("IMAGE", 0) or 0), _PBR_MAX_IMAGE_REFS)
    # World Labs accepts one still (standalone or an Image Gen result) OR a
    # prompt. The catalog may omit a connectable image input, so inject an
    # optional IMAGE socket the same way mesh features inject MESH.
    if node.action_type == 'WORLD_LABS' and not any(
        "IMAGE" in socket.get("accepted_types", ())
        for socket in input_contract["sockets"]
    ):
        input_contract["sockets"].insert(
            0,
            {
                "id": "image",
                "label": iface_("Image"),
                "accepted_types": ["IMAGE"],
                "required": False,
                "group_id": "image",
                "repeatable": False,
            },
        )
        limits = input_contract.setdefault("limits", {})
        limits["IMAGE"] = max(int(limits.get("IMAGE", 0) or 0), 1)
    if node.action_type == 'MODEL_3D':
        from .model_3d_views import apply_view_sockets
        apply_view_sockets(input_contract, model)
    if node.action_type == 'CHARACTER_PARTS':
        from .character_parts_schema import require_character_image
        require_character_image(input_contract)
    if node.action_type == 'IMAGE_GEN':
        from .image_purpose_node import apply_node_purpose
        apply_node_purpose(node, model, input_contract)
    parameters = model.get("parameters") or {}
    if not isinstance(parameters, dict):
        parameters = {}
    # The catalog's own spec wins over an injected one of the same name.
    parameters = {**injected_parameters(node.action_type), **parameters}
    schema_json = json.dumps(
        {
            "service": service_key,
            "model": model_slug,
            "parameters": parameters,
            "inputs": input_contract,
            "purpose": getattr(node, "purpose_id", ""),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    if (
        node.schema_json == schema_json
        and len(node.input_sockets) == len(input_contract["sockets"])
    ):
        refresh_node_parameter_visibility(node)
        refresh_node_height(node)
        if _scene is not None:
            from .node_graph import reconcile_node_links

            reconcile_node_links(_scene, node)
        return

    # Preserve user-edited values across a SAME-model refresh (catalog reload,
    # visibility change) — but when the service/model actually changes, reset
    # every parameter to the NEW model's defaults. Otherwise a param shared by
    # name across models (e.g. face_count) kept the previous model's value while
    # model-specific params reset, an inconsistent, stale field.
    try:
        previous_schema = json.loads(node.schema_json or "{}")
    except (TypeError, ValueError):
        previous_schema = {}
    model_changed = (
        previous_schema.get("service") != service_key
        or previous_schema.get("model") != model_slug
    )
    old_values = (
        {}
        if model_changed
        else {parameter.name: _parameter_value(parameter) for parameter in node.parameters}
    )
    node.parameters.clear()
    node.input_sockets.clear()
    for spec in input_contract["sockets"]:
        socket = node.input_sockets.add()
        socket.socket_id = spec["id"]
        socket.label = spec["label"]
        socket.accepted_types = ",".join(spec["accepted_types"])
        socket.required = spec["required"]
        socket.group_id = spec["group_id"]
        socket.repeatable = spec["repeatable"]
    ordered = sorted(
        parameters.items(),
        key=lambda item: ((item[1] or {}).get("order") or 0, item[0]),
    )
    for name, raw_spec in ordered:
        if not isinstance(raw_spec, dict) or raw_spec.get("visible") is False:
            continue
        # MASK_DETAIL sets number_of_images from its own "Views per Component"
        # control, so hide the catalog's duplicate on the mask node.
        if node.action_type == 'MASK_DETAIL' and str(name) == "number_of_images":
            continue
        spec = dict(raw_spec)
        parameter = node.parameters.add()
        # Catalog-published text lands in RNA that C++ reads into fixed stack
        # buffers, so it is bounded here as well as by each property's maxlen.
        # ``name`` is deliberately NOT bounded: it is the payload key sent to
        # the backend, C++ never reads it, and truncating it would corrupt the
        # request rather than protect anything.
        parameter.name = str(name)
        parameter.label = _clamp(
            spec.get("label") or name.replace("_", " ").title(), GRAPH_LABEL_MAXLEN
        )
        parameter.description = str(spec.get("description") or "")
        parameter.widget = _clamp(spec.get("widget") or "", GRAPH_WIDGET_MAXLEN)
        parameter.group = _clamp(spec.get("group") or "", GRAPH_LABEL_MAXLEN)
        parameter.required = bool(spec.get("required", False))
        parameter.order = int(spec.get("order") or 0)
        parameter.visible_if_json = json.dumps(spec.get("visible_if") or {})
        choices = _choices(spec)
        parameter.choices_json = json.dumps(choices, separators=(",", ":"))
        ptype = str(spec.get("type") or "string").lower()
        if choices and ptype == "array":
            parameter.parameter_type = 'ARRAY'
        elif choices:
            parameter.parameter_type = 'ENUM'
        elif ptype == "boolean":
            parameter.parameter_type = 'BOOLEAN'
        elif ptype == "integer":
            parameter.parameter_type = 'INTEGER'
        elif ptype in {"number", "float"}:
            parameter.parameter_type = 'FLOAT'
        else:
            parameter.parameter_type = 'STRING'
        if spec.get("min") is not None:
            parameter.minimum = float(spec["min"])
        if spec.get("max") is not None:
            parameter.maximum = float(spec["max"])
        _assign_default(parameter, spec, choices, old_values.get(str(name)))

    node.schema_json = schema_json
    refresh_node_parameter_visibility(node)
    refresh_node_height(node)
    if _scene is not None:
        from .node_graph import reconcile_node_links

        reconcile_node_links(_scene, node)


def reset_node_parameters(node) -> None:
    """Restore this node's parameters to the catalog model defaults.

    Backs the toolbar's Reset action: for every current parameter it re-derives
    the catalog spec's default (``_assign_default`` with ``old_value=None`` so the
    saved value is discarded), then re-evaluates ``visible_if``. The prompt is
    intentionally left untouched — it is user text, not a catalog parameter.
    """
    if node.action_type == 'ASSEMBLE':
        return reset_assemble_parameters(node)
    service_key = node_service_key(node)
    model_slug = node_model_slug(node)
    try:
        from mixar.bootstrap.generation_catalog_cache import get_model

        model = get_model(service_key, model_slug) or {}
    except Exception:
        model = {}
    parameters = model.get("parameters")
    if not isinstance(parameters, dict):
        parameters = {}
    parameters = {**injected_parameters(node.action_type), **parameters}
    for parameter in node.parameters:
        raw_spec = parameters.get(parameter.name)
        spec = dict(raw_spec) if isinstance(raw_spec, dict) else {}
        _assign_default(parameter, spec, _choices(spec), None)
    refresh_node_parameter_visibility(node)


def sync_all_node_schemas() -> None:
    """Refresh saved nodes after the backend catalog is atomically swapped."""
    import bpy
    from mixar.bootstrap.generation_catalog_cache import (
        get_default_model_slug,
        get_model,
        get_services,
    )

    for scene in bpy.data.scenes:
        for node in getattr(scene, "mixie_moodboard_action_nodes", ()):
            # Per-node isolation: one node whose service/model no longer
            # resolves must not strand every node after it — including every
            # node in every later scene — on the previous catalog. The failure
            # is named rather than swallowed, because a stale dropdown looks
            # exactly like a node nobody has touched.
            try:
                _sync_one_node_schema(
                    scene, node, get_services, get_model, get_default_model_slug
                )
            except Exception as exc:
                logger.error(
                    "Catalog refresh failed for moodboard node %s (%s): %s",
                    getattr(node, "node_id", "?"),
                    getattr(node, "action_type", "?"),
                    exc,
                )


def _sync_one_node_schema(
    scene, node, get_services, get_model, get_default_model_slug
) -> None:
    """Re-resolve one node's service/model against the current catalog."""
    capability = _capability_for_action(node.action_type)
    services = services_for_action(
        node.action_type,
        get_services(capability, surface="moodboard"),
    )
    service_keys = [service.get("key") for service in services if service.get("key")]
    service_key = node_service_key(node)
    if service_keys and service_key not in service_keys:
        service_key = service_keys[0]
    model_slug = node_model_slug(node)
    if service_key and get_model(service_key, model_slug) is None:
        model_slug = get_default_model_slug(service_key) or ""
    set_node_selection(node, service_key, model_slug)
    sync_node_schema(scene, node)
