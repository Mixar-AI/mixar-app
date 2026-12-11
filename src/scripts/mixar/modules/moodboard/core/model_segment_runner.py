# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""One mask-tool cut-out, start to finish, on a worker thread.

Draw the marker, queue an ``image_gen`` ``segment`` job, poll it, download the
cut-out and turn it into a mask. Every collaborator is injected so the whole
lifecycle is tested without a network or Blender; the manager supplies the
real ones and hands the outcome back to the main thread.
"""

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Sequence, Tuple

from mixar.config.logging_config import get_logger

from . import model_segment

logger = get_logger(__name__)

FAILED_STATUSES = frozenset({"FAILED", "CANCELLED", "DLQ"})


@dataclass
class SegmentRequest:
    """Everything one cut-out needs, captured on the main thread."""

    source: bytes
    model: str
    box: Optional[Mapping[str, float]] = None
    points: Optional[Sequence[Mapping[str, float]]] = None
    mask: Optional[bytes] = None
    prompt: str = ""
    idempotency_key: str = field(default_factory=lambda: str(uuid.uuid4()))


@dataclass
class Collaborators:
    """The runner's I/O, injected."""

    enqueue: Callable[..., Any]
    status: Callable[[str], Any]
    download: Callable[[str], bytes]
    is_cancelled: Callable[[], bool] = lambda: False
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


def _inner(response) -> Mapping[str, Any]:
    data = getattr(response, "data", None) or {}
    inner = data.get("data", data) if isinstance(data, Mapping) else {}
    return inner if isinstance(inner, Mapping) else {}


def _failure_text(inner: Mapping[str, Any]) -> str:
    return str(inner.get("user_message") or inner.get("error") or "Segmentation failed")


def run_segment(
    request: SegmentRequest,
    io: Collaborators,
    *,
    timeout_s: float,
    poll_interval_s: float,
) -> Tuple[bool, Optional[bytes], str]:
    """Return ``(success, mask_png, message)``. Never raises.

    ``message`` is ``"cancelled"`` when the tool went away mid-flight, so the
    manager can drop the result without a toast.
    """
    try:
        marker = model_segment.draw_marker(
            request.source, box=request.box, points=request.points, mask=request.mask,
        )
        payload = model_segment.segment_payload(request.source, marker, request.prompt)
        submitted = _inner(io.enqueue(
            model_segment.SERVICE_KEY, request.model, payload,
            idempotency_key=request.idempotency_key,
        ))
        payload = None
        deadline = io.clock() + timeout_s
        inner = submitted
        job_id = str(submitted.get("job_id") or "")
        while inner.get("status") != "DONE":
            if inner.get("status") in FAILED_STATUSES:
                return False, None, _failure_text(inner)
            if io.is_cancelled():
                return False, None, "cancelled"
            if not job_id:
                return False, None, "Segmentation was not queued"
            if io.clock() >= deadline:
                return False, None, "Segmentation timed out"
            io.sleep(poll_interval_s)
            inner = _inner(io.status(job_id))
        urls = model_segment.result_image_urls(inner)
        if not urls:
            return False, None, "No object in the selection: empty mask"
        if io.is_cancelled():
            return False, None, "cancelled"
        cutout = io.download(urls[0])
        size = model_segment.image_size(request.source)
        return True, model_segment.cutout_to_mask(cutout, size), "Success"
    except ValueError as exc:
        return False, None, str(exc)
    except Exception as exc:  # noqa: BLE001 — every outcome must reach the tool
        from .mask_tool_feedback import error_message

        logger.warning("[ModelSegment] cut-out failed: %s", exc)
        return False, None, error_message(exc)
