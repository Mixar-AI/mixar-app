# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mask-tool segmentation on an image model's ``segment`` task.

Magic Select, Box and Lasso keep the call shape they had on the retired GPU
(SAM3) service: ``queue_upload`` prepares an image once, then each
``request_*`` call returns ``(success, mask_png, message)`` to its callback
on the main thread. Preparing is local now (the source bytes are kept, nothing
is uploaded ahead of a request), and each request is one ``image_gen`` job with
task ``segment`` on the catalog model that offers it. A worker draws the
selection marker (:mod:`model_segment_runner`); the main thread then submits a
:class:`segment_mask_job.SegmentMaskJob` to the image-generation queue, so a
cut-out gets the same progress toast, Queue row and cancel as any generation.
"""

import queue
import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Tuple

import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import rpt_

from . import model_segment
from .model_segment_runner import SegmentRequest, build_request_payload

logger = get_logger(__name__)

SegmentCallback = Callable[[bool, Optional[bytes], str], None]
UploadCallback = Callable[[bool, str], None]
UNAVAILABLE = "Segmentation is unavailable right now: no image model offers it"


@dataclass
class _Prepared:
    source: bytes
    size: Tuple[int, int]
    generation: int


def segment_model_slug() -> str:
    """The catalog ``image_gen`` model that runs ``segment`` ("" if none)."""
    try:
        from mixar.bootstrap.generation_catalog_cache import get_models

        return model_segment.pick_task_model(
            get_models(model_segment.SERVICE_KEY), model_segment.SEGMENT_TASK
        )
    except Exception as exc:  # noqa: BLE001 — a missing catalog fails closed
        logger.debug("[ModelSegment] catalog lookup failed: %s", exc)
        return ""


_PUMP_INTERVAL_SECONDS = 0.25


def _call(callback: Callable, *args) -> None:
    try:
        callback(*args)
    except Exception as exc:  # noqa: BLE001 — a tool callback must not kill the timer
        logger.error("[ModelSegment] callback failed: %s", exc, exc_info=True)


def _defer(callback: Callable, *args) -> None:
    """Main thread only: run ``callback(*args)`` at the next timer pass."""
    def _run():
        _call(callback, *args)
        return None

    bpy.app.timers.register(_run, first_interval=0.0)


class SceneSegmentManager:
    """Prepared sources per image and in-flight cut-outs, main thread only."""

    def __init__(self):
        self._prepared: Dict[str, _Prepared] = {}
        self._generation: Dict[str, int] = {}
        self._lock = threading.RLock()
        # Worker threads never touch bpy (timers included): they post the
        # outcome here and a timer the MAIN thread registered drains it.
        self._outcomes: "queue.SimpleQueue[tuple]" = queue.SimpleQueue()
        self._in_flight = 0
        self._pumping = False

    def _start_pump(self) -> None:
        """Main thread: keep one drain timer alive while cut-outs run."""
        self._in_flight += 1
        if not self._pumping:
            self._pumping = True
            # Persistent: a file load mid-request must not drop the pump and
            # leave _pumping stuck True (no tool would ever call back again).
            bpy.app.timers.register(
                self._pump, first_interval=_PUMP_INTERVAL_SECONDS, persistent=True
            )

    def _pump(self) -> Optional[float]:
        while True:
            try:
                callback, name, args = self._outcomes.get_nowait()
            except queue.Empty:
                break
            self._in_flight = max(0, self._in_flight - 1)
            # A file load can free the image while the cut-out ran.
            if callback is not None and bpy.data.images.get(name) is not None:
                _call(callback, *args)
        if self._in_flight == 0:
            self._pumping = False
            return None
        return _PUMP_INTERVAL_SECONDS

    # -- preparation -----------------------------------------------------

    def is_ready(self, image) -> bool:
        if image is None:
            return False
        with self._lock:
            return image.name in self._prepared

    def is_uploading(self, image) -> bool:
        return False

    def get_uploaded_image_size(self, image) -> Optional[Tuple[int, int]]:
        """``(width, height)`` of the prepared source; masks match it."""
        if image is None:
            return None
        with self._lock:
            prepared = self._prepared.get(image.name)
        return prepared.size if prepared else None

    def queue_upload(self, image, img_item=None, on_complete: Optional[UploadCallback] = None) -> bool:
        """Prepare *image* for cut-outs; ``on_complete(ok, message)`` follows."""
        if image is None:
            if on_complete:
                _defer(on_complete, False, rpt_("No image provided"))
            return False
        if not segment_model_slug():
            if on_complete:
                _defer(on_complete, False, UNAVAILABLE)
            return False
        if not self.is_ready(image):
            try:
                from .scene_segment_image import compress_image_for_scene_segment

                source = compress_image_for_scene_segment(image, img_item)
                size = model_segment.image_size(source)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[ModelSegment] could not prepare %s: %s", image.name, exc)
                if on_complete:
                    _defer(on_complete, False, str(exc) or rpt_("Couldn't prepare the image"))
                return False
            with self._lock:
                generation = self._generation.get(image.name, 0)
                self._prepared[image.name] = _Prepared(source, size, generation)
        if on_complete:
            _defer(on_complete, True, "")
        return True

    def reset_image(self, image) -> None:
        """Forget *image*; results still in flight for it are dropped."""
        if image is None:
            return
        with self._lock:
            self._prepared.pop(image.name, None)
            self._generation[image.name] = self._generation.get(image.name, 0) + 1

    def clear_all(self) -> None:
        with self._lock:
            for name in list(self._prepared) + list(self._generation):
                self._generation[name] = self._generation.get(name, 0) + 1
            self._prepared.clear()

    # -- requests --------------------------------------------------------

    def request_segmentation(self, image, points: List[Mapping], on_complete: Optional[SegmentCallback] = None) -> bool:
        return self._request(image, on_complete, points=list(points or ()))

    def request_box_segmentation(self, image, box: Mapping, on_complete: Optional[SegmentCallback] = None) -> bool:
        return self._request(image, on_complete, box=dict(box))

    def request_mask_segmentation(self, image, mask_bytes: bytes, on_complete: Optional[SegmentCallback] = None) -> bool:
        return self._request(image, on_complete, mask=mask_bytes)

    def _request(self, image, on_complete, **selection) -> bool:
        def finish(success, mask, message):
            if on_complete:
                _defer(on_complete, success, mask, message)

        if image is None:
            finish(False, None, rpt_("No image provided"))
            return False
        with self._lock:
            prepared = self._prepared.get(image.name)
        if prepared is None:
            # Same marker the tools already re-prepare on.
            finish(False, None, "expired")
            return False
        model = segment_model_slug()
        if not model:
            finish(False, None, UNAVAILABLE)
            return False
        # The restricted-connection block is per thread: read it HERE, on the
        # caller's thread, before handing the submit to a worker.
        from ...common.job_queue.core.blocked_features import check_direct_submit

        try:
            check_direct_submit()
        except PermissionError as exc:
            finish(False, None, str(exc))
            return False
        name = image.name
        request = SegmentRequest(
            source=prepared.source, model=model, image_name=name, **selection
        )

        def cancelled() -> bool:
            with self._lock:
                return self._generation.get(name, 0) != prepared.generation

        def work():
            # Worker: draw the marker and build the payload (PIL, no bpy).
            # Exactly one outcome per request so the pump always winds down.
            try:
                outcome = (self._submit, name, (request, prepared.size, on_complete, cancelled))
                request.payload = build_request_payload(request)
            except Exception as exc:  # noqa: BLE001
                from .mask_tool_feedback import error_message

                outcome = (on_complete, name, (False, None, error_message(exc)))
            finally:
                self._outcomes.put(outcome)

        self._start_pump()
        threading.Thread(target=work, name="mixar-model-segment", daemon=True).start()
        return True

    def _submit(self, request: SegmentRequest, size, on_complete, cancelled) -> None:
        """Main thread: queue the cut-out like any other generation."""
        if cancelled():
            return
        from ...common.job_queue.constants import FEATURE_IMAGEGEN
        from ...common.job_queue.core.helpers import get_queue_with_listener
        from .segment_mask_job import CANCELLED, SegmentMaskJob, report_outcomes

        def on_outcome(success, mask, message):
            if message == CANCELLED or cancelled() or on_complete is None:
                return
            # Deferred: the queue is mid-notify, and a tool may queue its next
            # cut-out from the callback.
            _defer(on_complete, success, mask, message)

        tool = request.tool_label()
        job = SegmentMaskJob(
            label=f"MaskTool:{request.idempotency_key}",
            display_label=f"{tool}: {request.image_name}"[:40],
            service=model_segment.SERVICE_KEY,
            origin_capability_key="image_gen",
            job_type=model_segment.SERVICE_KEY,
            model=request.model,
            payload=request.payload,
            fail_message="Segmentation failed",
            mask_size=tuple(size),
            on_outcome=on_outcome,
        )
        job.submit_idempotency_key = request.idempotency_key
        request.payload = None
        queue = get_queue_with_listener(FEATURE_IMAGEGEN, report_outcomes)
        if not queue.submit(job):
            job.on_outcome = None
            if on_complete:
                on_complete(False, None, "Segmentation was not queued")


_scene_segment_manager: Optional[SceneSegmentManager] = None


def get_scene_segment_manager() -> SceneSegmentManager:
    """Return the process-wide moodboard segmentation manager."""
    global _scene_segment_manager
    if _scene_segment_manager is None:
        _scene_segment_manager = SceneSegmentManager()
    return _scene_segment_manager
