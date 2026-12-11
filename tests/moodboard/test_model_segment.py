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
    Collaborators,
    SegmentRequest,
    run_segment,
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


# -- runner lifecycle -----------------------------------------------------------

class _Resp:
    def __init__(self, inner):
        self.data = {"data": inner}


def _cutout_bytes():
    cut = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    cut.paste((1, 1, 1, 255), (50, 25, 150, 75))
    buffer = io.BytesIO()
    cut.save(buffer, format="PNG")
    return buffer.getvalue()


def _io(statuses, enqueue_inner=None, cancelled=lambda: False):
    calls = {"enqueue": [], "status": 0, "sleep": 0}
    now = [0.0]

    def enqueue(service, model, payload, idempotency_key=None):
        calls["enqueue"].append((service, model, payload))
        return _Resp(enqueue_inner or {"job_id": "j1", "status": "PENDING"})

    def status(job_id):
        calls["status"] += 1
        return _Resp(statuses.pop(0))

    def sleep(seconds):
        calls["sleep"] += 1
        now[0] += seconds

    io_ = Collaborators(enqueue=enqueue, status=status, download=lambda url: _cutout_bytes(),
                        is_cancelled=cancelled, sleep=sleep, clock=lambda: now[0])
    return io_, calls


def _request(**kw):
    return SegmentRequest(source=_png(), model="nb3",
                          box={"x_min": 0.2, "y_min": 0.2, "x_max": 0.8, "y_max": 0.8}, **kw)


def test_runner_queues_polls_and_returns_a_mask():
    io_, calls = _io([{"status": "POLLING"},
                      {"status": "DONE", "result": {"images": [{"url": "u"}]}}])
    ok, mask, message = run_segment(_request(), io_, timeout_s=60, poll_interval_s=1)
    assert ok and message == "Success"
    service, model, payload = calls["enqueue"][0]
    assert (service, model) == ("image_gen", "nb3")
    assert payload["params"]["task"] == "segment"
    assert _open(mask).getpixel((100, 50)) == 255
    assert calls["status"] == 2


def test_runner_reports_the_job_failure_text():
    io_, _ = _io([{"status": "FAILED", "user_message": "Not enough credits"}])
    ok, mask, message = run_segment(_request(), io_, timeout_s=60, poll_interval_s=1)
    assert not ok and mask is None and message == "Not enough credits"


def test_runner_gives_up_at_the_deadline():
    io_, _ = _io([{"status": "POLLING"}] * 100)
    ok, _, message = run_segment(_request(), io_, timeout_s=5, poll_interval_s=2)
    assert not ok and message == "Segmentation timed out"


def test_runner_stops_quietly_when_the_tool_goes_away():
    io_, calls = _io([{"status": "POLLING"}] * 5, cancelled=lambda: True)
    ok, _, message = run_segment(_request(), io_, timeout_s=60, poll_interval_s=1)
    assert not ok and message == "cancelled" and calls["status"] == 0


def test_runner_maps_out_of_credits_to_the_marker(monkeypatch):
    from mixar.modules.common.api.exceptions import InsufficientCreditsError
    from mixar.modules.moodboard.constants import SCENE_SEGMENT_CREDITS_ERROR

    def enqueue(*a, **k):
        raise InsufficientCreditsError("402")

    io_ = Collaborators(enqueue=enqueue, status=None, download=None)
    ok, _, message = run_segment(_request(), io_, timeout_s=1, poll_interval_s=1)
    assert not ok and message == SCENE_SEGMENT_CREDITS_ERROR


def test_a_synchronous_done_needs_no_poll():
    io_, calls = _io([], enqueue_inner={"job_id": "j", "status": "DONE",
                                        "result": {"images": [{"url": "u"}]}})
    ok, _, _ = run_segment(_request(), io_, timeout_s=60, poll_interval_s=1)
    assert ok and calls["status"] == 0
