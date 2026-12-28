# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Unified Job Queue API Service.

Handles communication with the backend unified job queue:
- POST   /job-queue/jobs:       Submit a new job
- GET    /job-queue/jobs/{id}:  Get job status/result
- GET    /job-queue/jobs:       List user's jobs
- DELETE /job-queue/jobs/{id}:  Cancel a job

Responses are normalized to the Blender-side status names used by
existing concrete Job classes.
"""

import contextvars
import uuid
from contextlib import contextmanager
from typing import Callable, Optional
from urllib.parse import quote

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_

from ....auth.core.auth import get_access_token
from ..constants import APIModule
from ..exceptions import AuthenticationError
from ..request_queue import AsyncResponse
from ..response import APIResponse
from .base_service import BaseService

logger = get_logger(__name__)


#: Who asked for the job ("user", "mixar_agent", "mcp"), for the backend's
#: generation telemetry. Older backends ignore the header.
ORIGIN_HEADER = "X-Mixar-Job-Origin"
_submit_origin = contextvars.ContextVar("mixar_job_origin", default="")
_submit_cancelled = contextvars.ContextVar("mixar_job_cancelled", default=None)


@contextmanager
def submitting_as(origin: str, should_cancel=None):
    """Pass the job's origin and cancellation check to each submit or upload."""
    token = _submit_origin.set(origin or "")
    cancel_token = _submit_cancelled.set(should_cancel)
    try:
        yield
    finally:
        _submit_cancelled.reset(cancel_token)
        _submit_origin.reset(token)


_STATE_TO_STATUS = {
    "pending": "PENDING",
    "dispatched": "SUBMITTED",
    "running": "POLLING",
    "succeeded": "DONE",
    "failed": "FAILED",
    "dlq": "DLQ",
    "cancelled": "CANCELLED",
}


def _require_auth() -> None:
    token = get_access_token()
    if not token:
        raise AuthenticationError(
            message="Authentication required. Please login first.",
            status_code=401,
        )


class JobQueueService(BaseService):
    """API client for the backend unified job queue."""

    @property
    def module(self) -> APIModule:
        return APIModule.JOB_QUEUE

    @staticmethod
    def _normalize_response(response: APIResponse) -> APIResponse:
        """Adapt /job-queue response data to the job queue response envelope."""
        outer = response.data if isinstance(response.data, dict) else {}
        data = outer.get("data", outer) if isinstance(outer, dict) else {}
        if not isinstance(data, dict):
            return response

        state = str(data.get("state") or data.get("status") or "").lower()
        status = _STATE_TO_STATUS.get(state, data.get("status") or "")
        error = data.get("error")
        if isinstance(error, dict):
            error = error.get("message") or error.get("detail") or str(error)
        user_message = ""
        if status == "CANCELLED":
            user_message = n_("Generation was cancelled")
            error = error or n_("Cancelled")
        elif status == "FAILED":
            # The job queue's ``error`` is already a client-safe, per-class
            # sentence ("The generation was rejected by the provider's content
            # policy."); a fixed "Generation failed" here hid it from every
            # surface, since they all prefer user_message.
            user_message = str(error or "") or n_("Generation failed — please try again")

        normalized = {
            "job_id": data.get("job_id") or data.get("id"),
            "status": status,
            "queue_position": data.get("queue_position"),
            "result": data.get("result"),
            "error": error,
            "user_message": data.get("user_message") or user_message,
            # Why it failed, in the provider's own (backend-redacted) words,
            # its class and the provider's error code. None on older backends.
            "error_class": data.get("error_class"),
            "error_reason": data.get("error_reason"),
            "vendor_code": data.get("vendor_code"),
            "version": data.get("version"),
            "attempts": data.get("attempts"),
            "service": data.get("service"),
        }
        # Preserve omission for rolling deploys: older backends do not send
        # model, and a missing key must not erase the locally submitted value.
        if "model" in data:
            normalized["model"] = data.get("model")
        return APIResponse(
            success=response.success,
            status_code=response.status_code,
            data={
                "status": outer.get("status", "success"),
                "message": outer.get("message", response.message),
                "data": normalized,
            },
            message=response.message,
            headers=response.headers,
            raw=response.raw,
        )

    @classmethod
    def _wrap_success(cls, callback):
        if callback is None:
            return None

        def _wrapped(response):
            callback(cls._normalize_response(response))

        return _wrapped

    def enqueue(
        self,
        job_type: str,
        model: str,
        payload: dict,
        idempotency_key: Optional[str] = None,
        max_retries: Optional[int] = None,
        on_success: Optional[Callable[[APIResponse], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        on_complete: Optional[Callable[[AsyncResponse], None]] = None,
        timeout: float = 120.0,
    ) -> str:
        """POST /job-queue/jobs

        Args:
            max_retries: Backend retry budget override. Pass 0 for expensive
                vendor jobs that must never be re-billed on failure
                (e.g. World Labs worlds); None keeps the backend default.
            timeout: Request timeout in seconds.
        """
        from mixar.modules.common.job_queue.core.blocked_features import check_direct_submit
        check_direct_submit()  # Only a restricted connection's script, around the queue.
        _require_auth()
        idempotency_key = idempotency_key or str(uuid.uuid4())
        body = {
            "service": job_type,
            "model": model,
            "payload": payload,
            "idempotency_key": idempotency_key,
        }
        if max_retries is not None:
            body["max_retries"] = max_retries
        origin = _submit_origin.get()
        extra = {"headers": {ORIGIN_HEADER: origin}} if origin else {}
        return self.post_async(
            "jobs",
            json=body,
            **extra,
            should_cancel=_submit_cancelled.get(),
            on_success=self._wrap_success(on_success),
            on_error=on_error,
            on_complete=on_complete,
            timeout=timeout,
        )

    def enqueue_sync(
        self,
        job_type: str,
        model: str,
        payload: dict,
        idempotency_key: Optional[str] = None,
        timeout: float = 120.0,
    ) -> APIResponse:
        """POST /job-queue/jobs (synchronous).

        Background threads only — for a tool that owns its own small job
        lifecycle (the mask tools' cut-outs) rather than a queue card.
        """
        from mixar.modules.common.job_queue.core.blocked_features import check_direct_submit
        check_direct_submit()
        _require_auth()
        body = {
            "service": job_type,
            "model": model,
            "payload": payload,
            "idempotency_key": idempotency_key or str(uuid.uuid4()),
        }
        origin = _submit_origin.get()
        extra = {"headers": {ORIGIN_HEADER: origin}} if origin else {}
        return self._normalize_response(
            self.post("jobs", json=body, timeout=timeout, **extra)
        )

    def stage_media(
        self,
        *,
        media_kind: str,
        filename: str,
        content_type: str,
        content_length: Optional[int],
        body_factory: Callable[[], object],
        on_success: Optional[Callable[[APIResponse], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        on_complete: Optional[Callable[[AsyncResponse], None]] = None,
        purpose: str = "",
    ) -> str:
        """Stream one generation input to an ownership-scoped backend key.

        ``purpose`` selects the backend's validation + key prefix for the file
        (``video_upscale`` for a Video Upscale SOURCE clip); empty keeps the
        backend default (Seedance reference material), so every existing
        caller is unchanged. ``content_length=None`` sends no header: the
        body is produced on the worker thread (e.g. a PNG encoded there) and
        ``requests`` sizes the in-memory stream itself.
        """
        _require_auth()
        if media_kind not in {"image", "video"}:
            raise ValueError(f"Unsupported media kind: {media_kind!r}")
        path = f"uploads/{media_kind}"
        if purpose:
            path = f"{path}?purpose={quote(str(purpose), safe='')}"
        headers = {
            "Content-Type": content_type or "application/octet-stream",
            "X-File-Name": quote(filename, safe=""),
        }
        if content_length is not None:
            headers["Content-Length"] = str(max(0, int(content_length)))
        return self.post_async(
            path,
            data_factory=body_factory,
            should_cancel=_submit_cancelled.get(),
            headers=headers,
            on_success=on_success,
            on_error=on_error,
            on_complete=on_complete,
            timeout=300.0,
        )

    def get_job_status(
        self,
        job_id: str,
        on_success: Optional[Callable[[APIResponse], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        on_complete: Optional[Callable[[AsyncResponse], None]] = None,
    ) -> str:
        """GET /job-queue/jobs/{job_id} (async)"""
        _require_auth()
        return self.get_async(
            f"jobs/{job_id}",
            on_success=self._wrap_success(on_success),
            on_error=on_error,
            on_complete=on_complete,
        )

    def get_job_status_sync(self, job_id: str) -> "APIResponse":
        """GET /job-queue/jobs/{job_id} (synchronous).

        Safe to call from background threads — used by managers that
        poll from their own daemon threads.
        """
        _require_auth()
        return self._normalize_response(self.get(f"jobs/{job_id}"))

    def cancel_job(
        self,
        job_id: str,
        on_success: Optional[Callable[[APIResponse], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> str:
        """DELETE /job-queue/jobs/{job_id}"""
        _require_auth()
        return self.delete_async(
            f"jobs/{job_id}",
            on_success=self._wrap_success(on_success),
            on_error=on_error,
        )

    def get_queue_info(
        self,
        job_type: str,
        on_success: Optional[Callable[[APIResponse], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> str:
        """GET /job-queue/info/{job_type}"""
        _require_auth()
        return self.get_async(
            f"info/{job_type}",
            on_success=on_success,
            on_error=on_error,
        )


# Singleton
_service: Optional[JobQueueService] = None


def get_job_queue_service() -> JobQueueService:
    global _service
    if _service is None:
        _service = JobQueueService()
    return _service
