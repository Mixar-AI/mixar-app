# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Generate Image node purposes: catalog gate, payload contract, node wiring."""

from pathlib import Path

import pytest

from mixar.modules.moodboard.core import image_purpose as ip

ROOT = Path(__file__).resolve().parents[2]
MOODBOARD = ROOT / "src/scripts/mixar/modules/moodboard"
SPACE_MIXIE = ROOT / "src/source/blender/editors/space_mixie"

NB3 = {"slug": "nano-banana-3", "max_reference_images": 14, "image_tasks": [
    "inpaint", "segment", "remove_background", "layers", "upscale", "svg",
    "depth", "normals", "instance_segmentation",
]}


def _read(path):
    return path.read_text(encoding="utf-8")


# -- catalog gate --------------------------------------------------------------

def test_a_model_without_tasks_offers_only_generate():
    assert ip.offered_purposes({"slug": "other"}) == ["generate"]
    assert ip.offered_purposes(None) == ["generate"]


def test_a_task_model_offers_all_nine_purposes_in_menu_order():
    assert ip.offered_purposes(NB3) == [
        "generate", "layers", "segment", "remove_background", "inpaint", "upscale",
        "svg", "depth", "normals", "instance_segmentation",
    ]


def test_unknown_catalog_tasks_are_not_offered():
    assert ip.offered_purposes({"image_tasks": ["layers", "teleport"]}) == ["generate", "layers"]


def test_a_purpose_the_new_model_lacks_falls_back_to_generate():
    assert ip.resolve_purpose("layers", NB3) == "layers"
    assert ip.resolve_purpose("layers", {"slug": "other"}) == "generate"
    assert ip.resolve_purpose("", NB3) == "generate"


# -- payload contract (mirrors mixar-backend image_tasks.TASKS) ---------------

def _payload(purpose, images=("SRC",), prompt="", mask=None, params=None):
    return ip.build_purpose_payload(
        purpose, prompt=prompt, params=params or {"resolution": "2K"},
        images_b64=list(images), mask_b64=mask, max_reference_images=14,
    )


@pytest.mark.parametrize("purpose", [
    "layers", "remove_background", "depth", "normals", "instance_segmentation",
])
def test_source_tasks_send_one_source_image(purpose):
    payload = _payload(purpose)
    assert payload["params"] == {"resolution": "2K", "task": purpose}
    assert payload["reference_images_b64"] == ["SRC"]
    assert payload["reference_image_roles"] == ["source_image"]
    assert payload["prompt"] == ""  # the backend owns the task prompt


def test_layers_passes_the_optional_element_list_through():
    assert _payload("layers", prompt="  the lamp   and the sofa ")["prompt"] == (
        "the lamp and the sofa")


def test_source_tasks_refuse_zero_or_several_images():
    with pytest.raises(ValueError, match="Connect an image"):
        _payload("layers", images=())
    with pytest.raises(ValueError, match="takes one image"):
        _payload("layers", images=("A", "B"))


def test_cut_out_needs_a_description():
    with pytest.raises(ValueError, match="Describe"):
        _payload("segment")
    assert _payload("segment", prompt="the red chair")["prompt"] == "the red chair"


def test_edit_masked_area_sends_base_image_then_mask():
    payload = _payload("inpaint", prompt="a blue mug", mask="MASK")
    assert payload["reference_images_b64"] == ["SRC", "MASK"]
    assert payload["reference_image_roles"] == ["base_image", "edit_mask"]
    with pytest.raises(ValueError, match="Mask input"):
        _payload("inpaint", prompt="a blue mug")


def test_upscale_takes_no_prompt_and_up_to_fourteen_images():
    payload = _payload("upscale", images=("A", "B"), prompt="ignored")
    assert payload["prompt"] == ""
    assert payload["reference_images_b64"] == ["A", "B"]
    assert "reference_image_roles" not in payload
    with pytest.raises(ValueError, match="Too many"):
        _payload("upscale", images=tuple("x" * 15))


def test_vectorize_defaults_its_prompt_and_allows_no_image():
    payload = _payload("svg", images=())
    assert payload["prompt"] == ip.VECTORIZE_DEFAULT_PROMPT
    assert "reference_images_b64" not in payload


def test_only_edit_masked_area_adds_a_mask_socket():
    contract = {"sockets": [{"id": "reference_images:0"}], "limits": {"IMAGE": 1}}
    assert ip.apply_purpose_inputs(dict(contract, sockets=list(contract["sockets"])),
                                   "layers")["limits"] == {"IMAGE": 1}
    masked = ip.apply_purpose_inputs(
        {"sockets": [{"id": "reference_images:0"}], "limits": {"IMAGE": 1}}, "inpaint")
    assert [s["id"] for s in masked["sockets"]] == ["reference_images:0", ip.MASK_SOCKET_ID]
    assert masked["limits"]["IMAGE"] == 2
    # Idempotent across re-syncs.
    again = ip.apply_purpose_inputs(masked, "inpaint")
    assert [s["id"] for s in again["sockets"]].count(ip.MASK_SOCKET_ID) == 1


# -- node wiring (source pins: bpy operators are mocks here) -------------------

def test_purpose_is_saved_beside_a_transient_dropdown_and_copied():
    props = _read(MOODBOARD / "ui/moodboard_graph_properties.py")
    for prop in ("purpose: EnumProperty(", "purpose_id: StringProperty(",
                 "purpose_label: StringProperty(", "show_purpose: BoolProperty(",
                 "prompt_placeholder: StringProperty("):
        assert prop in props
    duplicate = _read(MOODBOARD / "core/node_duplicate.py")
    for field in ('"purpose_id"', '"purpose_label"', '"show_purpose"', '"prompt_placeholder"'):
        assert field in duplicate


def test_schema_sync_applies_the_purpose_and_rebuilds_on_change():
    schema = _read(MOODBOARD / "core/node_schema.py")
    assert "apply_node_purpose(node, model, input_contract)" in schema
    assert '"purpose": getattr(node, "purpose_id", "")' in schema


def test_run_dispatches_generate_to_the_existing_runner():
    execution = _read(MOODBOARD / "core/node_execution.py")
    assert "run_image_node(context, node, operator, _run_image)" in execution
    run = _read(MOODBOARD / "core/image_purpose_run.py")
    assert "if purpose == GENERATE:\n        return run_generate(context, node, operator)" in run
    assert "link.to_socket == MASK_SOCKET_ID" in run
    assert "image_to_png_bytes(mask.image)" in run  # lossless mask


def test_purpose_sits_between_model_and_settings_in_both_surfaces():
    popup = _read(MOODBOARD / "ui/operators/node_settings_ops.py")
    model = popup.index("draw_dropdown(model, node, 'model'")
    purpose = popup.index("draw_dropdown(purpose, node, 'purpose'")
    params = popup.index("for parameter in node.parameters:", model)
    assert model < purpose < params
    card = _read(SPACE_MIXIE / "mixie_draw_moodboard_node_settings.cc")
    assert card.index('"model",') < card.index('"purpose",') < card.index(
        'settings_button(block, node_id, "", left + width - settings_width,')
    assert 'RNA_boolean_get(node, "show_purpose")' in card
    # Same row as Model and Settings: one top, and the dropdowns share the width.
    assert "purpose_left, top - height, dropdowns_width - model_width - gap, height);" in card
    assert "const int model_width = show_purpose ? (dropdowns_width - gap) / 2 : dropdowns_width;" in card
    tile = _read(SPACE_MIXIE / "mixie_draw_moodboard_node_tile_controls.cc")
    assert '"prompt_placeholder"' in tile
