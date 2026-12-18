# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""A mask-tool cut-out as an ordinary job in the image-generation queue.

Magic Select, Box and Lasso each spend one ``image_gen`` call, so each runs
through the unified queue like any other generation: the "Generation in
progress" toast, a Queue row with its state, cancel, and the completion toast.
The job differs from an image generation only in what it does with the result:
instead of adding the cut-out as a card it turns its alpha into the tool's
mask and reports ``(success, mask_png, message)`` to the tool's callback,
exactly once, when the job reaches a terminal state.

The mask tools word their own failures (``mask_tool_feedback``), so the
queue's generic failure toast is suppressed for these jobs.
"""

import threading
from dataclasses import dataclass, field
from typing import Callable, Optional, Tuple

import bpy

from mixar.config.logging_config import get_logger

from ...common.job_queue.core.generic_jobs import SyncImageJob
from ...common.job_queue.core.job import JobState
from . import model_segment

logger = get_logger(__name__)

CANCELLED = "cancelled"
_POLL_SECONDS = 0.1


@dataclass
class SegmentMaskJob(SyncImageJob):
    """One cut-out; ``on_outcome(success, mask_png, message)`` on the main thread."""

    mask_size: Tuple[int, int] = (0, 0)
    on_outcome: Optional[Callable] = field(default=None, repr=False)
    mask_png: bytes = field(default=b"", repr=False)
    _outcome_sent: bool = field(default=False, repr=False)

    def __post_init__(self) -> None:
        super().__post_init__()
        # The tool raises its own worded toast (or the credits banner).
        self._failure_notified = True

    def handle_result(self, result_files, on_done, on_error):
        urls = list(self._image_urls)
        if not urls:
            on_error("No object in the selection: empty mask")
            return True
        size = tuple(self.mask_size)
        box = {}

        def work():
            # Worker: no bpy. The download is https-only and size-capped.
            try:
                from .result_fetch import fetch

                box["mask"] = model_segment.cutout_to_mask(fetch(urls[0]), size)
            except ValueError as exc:
                box["error"] = str(exc)
            except Exception as exc:  # noqa: BLE001 — every outcome reaches the tool
                from .mask_tool_feedback import error_message

                logger.warning("[SegmentMaskJob] cut-out download failed: %s", exc)
                box["error"] = error_message(exc) or "Segmentation failed"

        worker = threading.Thread(target=work, name="mixar-segment-mask", daemon=True)
        worker.start()

        def land():
            if worker.is_alive():
                return _POLL_SECONDS
            if self.state != JobState.RUNNING_DOWNLOAD:
                return None  # cancelled while downloading
            if "mask" in box:
                self.mask_png = box["mask"]
                on_done("")
            else:
                self.user_message = box.get("error", "")
                on_error(box.get("error", ""))
            return None

        bpy.app.timers.register(land, first_interval=_POLL_SECONDS)
        return True

    def outcome(self) -> Tuple[bool, Optional[bytes], str]:
        """``(success, mask_png, message)`` for a terminal job."""
        if self.state == JobState.SUCCESS and self.mask_png:
            return True, self.mask_png, "Success"
        if self.state == JobState.CANCELLED:
            return False, None, CANCELLED
        from ...common.job_queue.core.error_helpers import OUT_OF_CREDITS_MESSAGE
        from ..constants import SCENE_SEGMENT_CREDITS_ERROR

        if self.error_class == "credits" or self.user_message == OUT_OF_CREDITS_MESSAGE:
            return False, None, SCENE_SEGMENT_CREDITS_ERROR
        return False, None, self.user_message or self.error or "Segmentation failed"


def report_outcomes(queue) -> None:
    """Queue listener: hand each finished cut-out to its tool, once."""
    for job in queue.snapshot():
        if not isinstance(job, SegmentMaskJob) or job._outcome_sent:
            continue
        if job.state not in (JobState.SUCCESS, JobState.FAILED, JobState.CANCELLED):
            continue
        job._outcome_sent = True
        callback, job.on_outcome = job.on_outcome, None
        result = job.outcome()
        job.mask_png = b""
        if callback is None:
            continue
        try:
            callback(*result)
        except Exception as exc:  # noqa: BLE001 — a tool callback must not break the queue
            logger.error("[SegmentMaskJob] tool callback failed: %s", exc, exc_info=True)
