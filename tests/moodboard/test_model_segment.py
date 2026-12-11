# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mask-tool cut-outs on an image model's ``segment`` task (no GPU service)."""

import base64
import io

import pytest
from PIL import Image

from mixar.modules.moodboard.core import model_segment
from mixar.modules.moodboard.core.model_segment_runner import (
    SegmentRequest,
    build_request_payload,
)


def _png(size=(200, 100), mode="RGB", color=(0, 128, 0)):
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _open(data):
    return Image.open(io.BytesIO(data))


# -- catalog gating ------------------------------------------------------------

def test_only_models_publishing_the_task_are_picked():
    models = [
        {"slug": "pro", "image_tasks": []},
        {"slug": "nb3", "image_tasks": ["segment", "layers"]},
        {"slug": "off", "image_tasks": ["segment"], "enabled": False},
    ]
    assert model_segment.pick_task_model(models, "segment") == "nb3"
    assert model_segment.pick_task_model(models, "upscale") == ""
    assert model_segment.pick_task_model([], "segment") == ""


def test_the_service_default_wins_among_offering_models():
    models = [
        {"slug": "a", "image_tasks": ["segment"]},
        {"slug": "b", "image_tasks": ["segment"], "is_default": True},
    ]
    assert model_segment.pick_task_model(models, "segment") == "b"


# -- marker --------------------------------------------------------------------

def test_box_marker_is_drawn_in_red_at_the_normalized_rect():
    marked = _open(model_segment.draw_marker(
        _png(), box={"x_min": 0.25, "y_min": 0.2, "x_max": 0.75, "y_max": 0.8}))
    assert marked.size == (200, 100)
    assert marked.getpixel((50, 50)) == (255, 0, 0)       # left edge
    assert marked.getpixel((100, 50)) == (0, 128, 0)      # inside untouched


def test_point_marker_uses_top_origin_and_skips_excludes():
    marked = _open(model_segment.draw_marker(_png(), points=[
        {"x": 0.5, "y": 0.1, "label": 1},
        {"x": 0.5, "y": 0.9, "label": 0},
    ]))
    assert marked.getpixel((100, 10)) == (255, 0, 0)
    assert marked.getpixel((100, 90)) == (0, 128, 0)


def test_lasso_marker_tints_the_selection_and_leaves_the_rest():
    mask = Image.new("L", (20, 10), 0)
    mask.paste(255, (0, 0, 10, 10))
    buffer = io.BytesIO()
    mask.save(buffer, format="PNG")
    marked = _open(model_segment.draw_marker(_png(), mask=buffer.getvalue()))
    inside = marked.getpixel((40, 50))
    assert inside[0] > 100 and inside[1] < 128               # tinted red
    assert marked.getpixel((180, 50)) == (0, 128, 0)


# -- payload and result ---------------------------------------------------------

def test_payload_sends_clean_then_marked_image_with_roles():
    payload = model_segment.segment_payload(b"src", b"mark", "  the  chair ")
    assert payload["params"] == {"task": "segment"}
    assert payload["reference_image_roles"] == ["source_image", "selection_marker"]
    assert [base64.b64decode(x) for x in payload["reference_images_b64"]] == [b"src", b"mark"]
    assert payload["prompt"] == "the chair"


def test_cutout_becomes_a_binary_mask_at_the_source_size():
    cut = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    cut.paste((9, 9, 9, 255), (0, 0, 200, 200))
    cut.paste((9, 9, 9, 8), (300, 0, 400, 200))               # trace alpha
    buffer = io.BytesIO()
    cut.save(buffer, format="PNG")
    mask = _open(model_segment.cutout_to_mask(buffer.getvalue(), (200, 100)))
    assert mask.size == (200, 100) and mask.mode == "L"
    assert mask.getpixel((20, 50)) == 255
    assert mask.getpixel((180, 50)) == 0
    assert set(mask.tobytes()) <= {0, 255}


def test_empty_or_opaque_cutouts_are_no_object():
    with pytest.raises(ValueError, match="empty mask"):
        model_segment.cutout_to_mask(_png(mode="RGBA", color=(0, 0, 0, 0)), (10, 10))
    with pytest.raises(ValueError, match="empty mask"):
        model_segment.cutout_to_mask(_png(), (10, 10))


def test_result_urls_found_in_any_envelope():
    assert model_segment.result_image_urls(
        {"status": "DONE", "result": {"data": {"images": [{"url": "u1"}, "u2"]}}}
    ) == ["u1", "u2"]


# -- request ------------------------------------------------------------------

def test_request_payload_marks_the_selection_and_names_its_tool():
    box = SegmentRequest(source=_png(), model="nb3",
                         box={"x_min": 0.2, "y_min": 0.2, "x_max": 0.8, "y_max": 0.8})
    payload = build_request_payload(box)
    assert payload["params"]["task"] == "segment"
    assert payload["reference_image_roles"] == ["source_image", "selection_marker"]
    assert box.tool_label() == "Box Mask"
    assert SegmentRequest(source=b"", model="m", points=[{}]).tool_label() == "Magic Select"
    assert SegmentRequest(source=b"", model="m", mask=b"x").tool_label() == "Lasso Mask"
