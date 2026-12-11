# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate Image node purpose: keep the node's controls in step with it.

Called from ``node_schema.sync_node_schema`` whenever the node's model,
catalog or purpose changes. The Purpose dropdown shows only when the selected
model offers tasks besides Generate; a purpose the new model does not offer
falls back to Generate. The prompt field, its hint and the Mask input follow
the purpose. Running is ``image_purpose_run``.
"""

from mixar.modules.common.i18n import iface_

from .image_purpose import (
    GENERATE,
    MASK_SOCKET_ID,
    PURPOSES,
    apply_purpose_inputs,
    offered_purposes,
    resolve_purpose,
)


def node_purpose(node, model=None) -> str:
    """The purpose this node runs: its saved one, if its model offers it."""
    if getattr(node, "action_type", "") != 'IMAGE_GEN':
        return GENERATE
    saved = str(getattr(node, "purpose_id", "") or GENERATE)
    if model is None:
        try:
            from mixar.bootstrap.generation_catalog_cache import get_model

            from .node_schema import node_model_slug, node_service_key

            model = get_model(node_service_key(node), node_model_slug(node))
        except Exception:
            model = None
    return resolve_purpose(saved, model)


def apply_node_purpose(node, model, input_contract: dict) -> None:
    """Mirror the purpose onto the node and its *input_contract* (in place)."""
    if node.action_type != 'IMAGE_GEN':
        return
    purpose = resolve_purpose(str(getattr(node, "purpose_id", "") or GENERATE), model)
    spec = PURPOSES[purpose]
    if getattr(node, "purpose_id", None) != purpose:
        node.purpose_id = purpose
    node.show_purpose = len(offered_purposes(model)) > 1
    node.purpose_label = spec.label  # untranslated: the native card translates it
    node.show_prompt = spec.prompt != "forbidden"
    node.prompt_placeholder = spec.placeholder
    _show_in_dropdown(node, purpose)
    apply_purpose_inputs(input_contract, purpose)
    for socket in input_contract.get("sockets", ()):
        if socket.get("id") == MASK_SOCKET_ID:
            socket["label"] = iface_(socket["label"])


def _show_in_dropdown(node, purpose: str) -> None:
    """Point the transient dropdown at the saved purpose without re-syncing."""
    from ..ui.moodboard_graph_properties import suppress_enum_mirror

    suppress_enum_mirror(True)
    try:
        if getattr(node, "purpose", None) != purpose:
            node.purpose = purpose
    except (TypeError, ValueError):
        pass  # the dropdown's items have not caught up; the saved id stands
    finally:
        suppress_enum_mirror(False)
