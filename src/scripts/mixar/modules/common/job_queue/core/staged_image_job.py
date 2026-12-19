# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Image job whose ONE source file is streamed to the backend before submit.

``SyncImageJob`` sends its payload as-is, which suits prompts and small
base64 references. An upscale source is a full-resolution image (up to 96
megapixels): base64 in the job JSON would triple its memory and bypass the
backend's measured staging. This job streams the file through
``POST /job-queue/uploads/image?purpose=<upload_purpose>`` (the backend
measures it and stamps its size into the key it returns), puts that key in
``payload[source_key_field]``, then submits like any image job. The result
downloads to the Moodboard through the normal image path.

A source that must be re-encoded arrives as raw pixels (the one ``foreach_get``
the main thread did); the PNG encode runs inside the upload's body factory,
i.e. on the request worker thread, never touching ``bpy``. A PNG over the
source's ``max_bytes`` is refused there, before a byte is sent, and the error
reaches the job through the upload's ``on_error`` like any staging failure.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

from .generic_jobs import SyncImageJob


def too_large_error(size: int, max_bytes: int, template: str) -> str:
    """Why a ``size``-byte source is refused, naming the limit (bpy-free).

    ``template`` is translated by the caller on the main thread and carries
    ``{size}`` / ``{limit}`` placeholders (both in MB). The limit is the
    catalog's ``max_size_mb`` as published (bytes were truncated from it, so
    round back instead of showing 15.99999 or flooring 2.5 to 2).
    """
    return template.format(size=f"{size / (1024 * 1024):.1f}",
                           limit=f"{round(max_bytes / (1024 * 1024), 2):g}")


def _png_body_factory(source: dict):
    """A body factory that encodes ``source``'s pixels to PNG on first call.

    Runs on the HTTP worker thread. The encoded bytes are kept for a retried
    request (an auth refresh calls the factory again) and the pixel buffer is
    dropped as soon as it is encoded.
    """
    state = {"pixels": source["pixels"], "png": None}
    width, height = int(source["width"]), int(source["height"])
    max_bytes = int(source.get("max_bytes") or 0)
    template = str(source.get("too_large_message") or
                   "The image file is {size} MB; the limit is {limit} MB")

    def factory():
        if state["png"] is None:
            from mixar.modules.common.utils.png_encode import float_pixels_to_png

            png = float_pixels_to_png(state["pixels"], width, height)
            state["pixels"] = None
            if max_bytes and len(png) > max_bytes:
                raise ValueError(too_large_error(len(png), max_bytes, template))
            state["png"] = png
        return io.BytesIO(state["png"])

    return factory


@dataclass
class StagedImageJob(SyncImageJob):
    """``SyncImageJob`` plus one staged source image.

    ``source_input`` carries ``filename``, ``mime_type`` and ONE of: ``bytes``
    (an in-memory copy, e.g. a packed image); ``filepath`` +
    ``file_size_bytes`` (streamed from disk on the upload thread); or
    ``pixels`` (flat float RGBA) + ``width`` / ``height`` / ``max_bytes`` /
    ``too_large_message`` (PNG-encoded on the upload thread).
    """

    source_input: dict = field(default_factory=dict, repr=False)
    upload_purpose: str = ""
    source_key_field: str = "image_s3_key"
    _staged_key: str = field(default="", repr=False)
    _png_factory: object = field(default=None, repr=False)

    @staticmethod
    def _response_data(response):
        outer = getattr(response, "data", None) or {}
        data = outer.get("data", outer) if isinstance(outer, dict) else {}
        return data if isinstance(data, dict) else {}

    def _body(self):
        """``(body_factory, content_length)``; None length = sized by the worker."""
        if self.source_input.get("pixels") is not None:
            # Built once: the factory owns the pixels (and then the PNG), so a
            # retried submit reuses the encode and the job holds no 2nd copy.
            self._png_factory = _png_body_factory(self.source_input)
            self.source_input = {
                k: v for k, v in self.source_input.items() if k != "pixels"
            }
        if self._png_factory is not None:
            return self._png_factory, None
        content = self.source_input.get("bytes")
        if content is not None:
            return (lambda data=bytes(content): io.BytesIO(data)), len(content)
        path = str(self.source_input.get("filepath") or "")
        if not path:
            raise ValueError("The source image has no data to upload")
        return (lambda p=path: open(p, "rb")), int(
            self.source_input.get("file_size_bytes") or 0
        )

    def submit(self, on_success, on_error) -> None:
        if self._staged_key:
            self.payload[self.source_key_field] = self._staged_key
            super().submit(on_success, on_error)
            return

        try:
            body_factory, content_length = self._body()
        except ValueError as exc:
            on_error(exc)
            return

        from mixar.modules.common.api.services.job_queue_service import (
            get_job_queue_service,
        )

        def _staged(response):
            key = str(self._response_data(response).get("s3_key") or "")
            if not key:
                on_error(ValueError("Media staging response omitted s3_key"))
                return
            self._staged_key = key
            self.source_input = {}  # the bytes are on the server now
            self._png_factory = None
            # A main-thread timer runs this after QueueManager's submitting_as
            # block has ended: the deferred enqueue re-states the job's origin.
            from mixar.modules.common.api.services.job_queue_service import (
                submitting_as,
            )
            with submitting_as(getattr(self, "origin", "")):
                self.submit(on_success, on_error)

        get_job_queue_service().stage_media(
            media_kind="image",
            filename=str(self.source_input.get("filename") or "source.png"),
            content_type=str(self.source_input.get("mime_type") or "image/png"),
            content_length=content_length,
            body_factory=body_factory,
            on_success=_staged,
            on_error=on_error,
            purpose=self.upload_purpose,
        )

    def release_resources(self) -> None:
        super().release_resources()
        self.source_input = {}
        self._png_factory = None
