# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sequential scene generation downloads and retries."""

import threading
from typing import Optional

import bpy
import requests as requests_lib

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import rpt_
from ...common.api.services.scene_gen_service import get_scene_gen_service
from ...common.api.response import APIResponse

logger = get_logger(__name__)

# Download retry configuration
MAX_DOWNLOAD_RETRIES = 3
RETRY_BASE_DELAY = 1.0  # seconds
RETRY_BACKOFF_MULTIPLIER = 2.0  # exponential backoff


class SceneGenDownloads:
    def _try_download_next(self, job_id: str):
        """Try to download the next object in sequence."""
        obj_data = None

        with self._download_lock:
            # Don't start if already downloading
            if self._downloading.get(job_id, False):
                return

            next_id = self._next_object_id.get(job_id, 0)
            pending = self._pending_objects.get(job_id, {})

            # Check if next object is ready
            if next_id not in pending:
                return

            # Set downloading flag and pop atomically (under lock)
            self._downloading[job_id] = True
            obj_data = pending.pop(next_id)
            self._pending_objects[job_id] = pending

        # Start download (outside lock - it's a long operation)
        self._download_object(job_id, obj_data)

    def _try_finish_job(self, job_id: str):
        """Finish job only if terminal status reached and all downloads complete."""
        with self._download_lock:
            # Check if we have a terminal status
            final_status = self._terminal_status.get(job_id)
            if not final_status:
                return

            # Check if still downloading
            if self._downloading.get(job_id, False):
                return

            # Check if there are pending objects
            pending = self._pending_objects.get(job_id, {})
            if pending:
                return

            # All done, finish the job (inside lock to prevent new downloads starting)
            self._finish_job(job_id, final_status)

    def _download_object(self, job_id: str, obj_data: dict):
        """Download a completed object in background thread."""
        object_id = obj_data.get("object_id")
        download_token = obj_data.get("download_token")
        download_url = obj_data.get("download_url")
        pose_data = obj_data.get("pose")

        logger.debug("[SceneGen] Downloading object %s...", object_id)

        # Note: _downloading flag is already set by _try_download_next before calling this

        # Mark as downloaded to prevent re-queuing
        downloaded = self._downloaded_objects.get(job_id, set())
        downloaded.add(object_id)
        self._downloaded_objects[job_id] = downloaded

        def download_api_call():
            try:
                if download_url:
                    # GPU queue path: download directly from S3 presigned URL
                    raw_resp = requests_lib.get(download_url, timeout=120)
                    raw_resp.raise_for_status()
                    response = APIResponse(
                        success=True,
                        status_code=200,
                        message="OK",
                        data={},
                        raw=raw_resp,
                    )
                else:
                    # Direct path: download via backend proxy
                    service = get_scene_gen_service()
                    response = service.download_object(job_id, download_token)

                def handle_download():
                    self._handle_download_response(job_id, response, pose_data, object_id, download_token, download_url)
                    return None

                bpy.app.timers.register(handle_download, first_interval=0.0)

            except Exception as e:
                error_msg = str(e)

                def handle_exception():
                    # Get current attempt count
                    attempts = self._download_attempts.get(job_id, {})
                    current_attempt = attempts.get(object_id, 0) + 1
                    attempts[object_id] = current_attempt
                    self._download_attempts[job_id] = attempts

                    # Clear downloading flag
                    with self._download_lock:
                        self._downloading[job_id] = False

                    # Remove from downloaded so it can be retried
                    if job_id in self._downloaded_objects:
                        self._downloaded_objects[job_id].discard(object_id)

                    if current_attempt < MAX_DOWNLOAD_RETRIES:
                        delay = RETRY_BASE_DELAY * (RETRY_BACKOFF_MULTIPLIER ** (current_attempt - 1))
                        logger.warning("[SceneGen] Download exception for object %s, retrying in %.1fs", object_id, delay)
                        self._retry_download(
                            job_id,
                            {"object_id": object_id, "download_token": download_token, "download_url": download_url, "pose": pose_data},
                            delay,
                        )
                    else:
                        logger.error("[SceneGen] Permanent failure for object %s: %s", object_id, error_msg)
                        self._handle_permanent_failure(job_id, object_id, error_msg)
                    return None

                bpy.app.timers.register(handle_exception, first_interval=0.0)

        thread = threading.Thread(target=download_api_call, daemon=True)
        thread.start()

    def _retry_download(self, job_id: str, obj_data: dict, delay: float):
        """Schedule a retry download after delay."""
        object_id = obj_data.get("object_id")

        def do_retry():
            # Re-queue the object for download
            with self._download_lock:
                pending = self._pending_objects.get(job_id, {})
                pending[object_id] = obj_data
                self._pending_objects[job_id] = pending

            # Try to download (will be picked up if not already downloading)
            self._try_download_next(job_id)
            return None

        bpy.app.timers.register(do_retry, first_interval=delay)

    def _handle_permanent_failure(self, job_id: str, object_id: int, error_msg: str):
        """Handle a permanently failed download."""
        # Track failed object
        if job_id not in self._failed_objects:
            self._failed_objects[job_id] = []
        self._failed_objects[job_id].append((object_id, error_msg))

        # Notify via callback
        callback = self._error_callbacks.get(job_id)
        if callback:
            try:
                callback(object_id, error_msg)
            except Exception as e:
                logger.error("[SceneGen] Error callback failed: %s", e)

        # Move to next object
        self._next_object_id[job_id] = object_id + 1
        self._try_download_next(job_id)
        self._try_finish_job(job_id)

    def _handle_download_response(
        self,
        job_id: str,
        response: APIResponse,
        pose_data: Optional[dict],
        object_id: int,
        download_token: str,
        download_url: Optional[str] = None,
    ):
        """Handle download response on main thread."""
        # Clear downloading flag (under lock to synchronize with _try_finish_job)
        with self._download_lock:
            self._downloading[job_id] = False

        if not response.success:
            logger.error("[SceneGen] Download failed: %s", response.message)

            # Get current attempt count
            attempts = self._download_attempts.get(job_id, {})
            current_attempt = attempts.get(object_id, 0) + 1
            attempts[object_id] = current_attempt
            self._download_attempts[job_id] = attempts

            # Remove from downloaded so it can be retried
            if job_id in self._downloaded_objects:
                self._downloaded_objects[job_id].discard(object_id)

            if current_attempt < MAX_DOWNLOAD_RETRIES:
                # Calculate backoff delay
                delay = RETRY_BASE_DELAY * (RETRY_BACKOFF_MULTIPLIER ** (current_attempt - 1))
                logger.warning("[SceneGen] Retrying object %s in %.1fs (attempt %s/%s)", object_id, delay, current_attempt + 1, MAX_DOWNLOAD_RETRIES)

                # Re-queue for retry
                obj_data = {
                    "object_id": object_id,
                    "download_token": download_token,
                    "download_url": download_url,
                    "pose": pose_data,
                }
                self._retry_download(job_id, obj_data, delay)
            else:
                # Permanent failure after max retries
                error_msg = rpt_("Failed after {attempts} attempts: {message}").format(
                    attempts=MAX_DOWNLOAD_RETRIES, message=response.message)
                logger.error("[SceneGen] Permanent failure for object %s: %s", object_id, error_msg)
                self._handle_permanent_failure(job_id, object_id, error_msg)
            return

        # Get GLB bytes from raw response
        glb_bytes = None
        if response.raw is not None:
            glb_bytes = response.raw.content

        if not glb_bytes:
            logger.error("[SceneGen] No GLB data received for object %s", object_id)
            # Move to next object
            self._next_object_id[job_id] = object_id + 1
            self._try_download_next(job_id)
            return

        logger.debug("[SceneGen] Downloaded object %s: %s bytes", object_id, len(glb_bytes))

        # Call import callback
        callback = self._import_callbacks.get(job_id)
        if callback:
            try:
                callback(glb_bytes, pose_data, object_id)
            except Exception as e:
                logger.error("[SceneGen] Import callback failed: %s", e)

        # Move to next object in sequence
        self._next_object_id[job_id] = object_id + 1

        # Try to download next object
        self._try_download_next(job_id)

        # Check if job should finish (all downloads complete)
        self._try_finish_job(job_id)
