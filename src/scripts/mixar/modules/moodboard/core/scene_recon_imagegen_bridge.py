# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bridge: SyncImageJob subclass that chains into scene reconstruction.

When scene reconstruction is triggered from a text prompt (no image),
we first generate an image via the imagegen queue, then chain straight
into the scene-recon queue once the image is ready.
"""

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_, rpt_
from mixar.modules.common.job_queue import get_queue
from mixar.modules.common.job_queue.constants import FEATURE_IMAGEGEN, FEATURE_SCENE_RECON
from mixar.modules.common.job_queue.core.job import JobState, TERMINAL_STATES
from mixar.modules.common.job_queue import SyncImageJob
from mixar.modules.common.job_queue.core.queue_download import job_scene, pinned_to_job

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Custom Job
# ---------------------------------------------------------------------------


@dataclass
class _SceneReconImageGenJob(SyncImageJob):
    """SyncImageJob that chains scene reconstruction after image download."""

    _stored_prompt: str = ""
    _recon_params: dict = field(default_factory=dict)
    _sidebar_available: bool = True

    def handle_result(self, result_files, on_done, on_error):
        """Download image, add to moodboard, then submit scene recon."""
        if not self._image_urls:
            on_error(n_("No image URLs in server response"))
            return True

        urls = list(self._image_urls)
        prompt = self._stored_prompt or self.prompt_text
        recon = dict(self._recon_params)
        sidebar_avail = self._sidebar_available
        job = self

        def _bg_download():
            temp_path = ""
            try:
                from mixar.modules.common.utils.image_utils import (
                    add_image_to_moodboard,
                    cleanup_temp_image,
                    compress_image_for_upload,
                    download_image_to_tempfile,
                    load_image_from_file,
                )

                timestamp = int(time.time())
                temp_path, _byte_count = download_image_to_tempfile(urls[0])

                def _chain():
                    # Pinned to the tab that queued the image: the image, the
                    # recon collection and the chained job (stamped at submit
                    # from the current scene) all belong there, not to the
                    # tab the window shows when this timer runs.
                    try:
                        if job.state != JobState.RUNNING_DOWNLOAD:
                            return
                        with pinned_to_job(job):
                            _chain_into_recon()
                    except Exception as e:
                        logger.error("Error chaining scene recon: %s", e)
                        on_error(rpt_("Error: {error}").format(error=e))
                    finally:
                        cleanup_temp_image(temp_path)
                    return None

                def _chain_into_recon():
                    img = load_image_from_file(
                        temp_path, f"scene_recon_{timestamp}",
                    )
                    add_image_to_moodboard(img, prompt)
                    logger.info(
                        "Generated image added to moodboard: %s", img.name,
                    )
                    image_bytes = compress_image_for_upload(img)

                    scene = bpy.context.scene
                    sidebar_tab = None
                    if sidebar_avail and hasattr(scene, "mixie_moodboard_sidebar"):
                        sidebar = scene.mixie_moodboard_sidebar
                        if hasattr(sidebar, "tab_scene_recon"):
                            sidebar_tab = sidebar.tab_scene_recon
                            sidebar_tab.stage_name = n_("Starting reconstruction...")
                            sidebar_tab.stage_detail = ""

                    from mixar.modules.moodboard.core.scene_recon_submission import (
                        submit_recon_job,
                    )

                    submit_recon_job(
                        scene, sidebar_tab, image_bytes, **recon,
                    )
                    on_done(img.name)

                bpy.app.timers.register(_chain, first_interval=0.0)
            except Exception as e:
                if temp_path:
                    cleanup_temp_image(temp_path)
                err = rpt_("Failed to download generated image: {error}").format(error=e)
                logger.error("[SceneRecon] %s", err)

                def _fail():
                    on_error(err)
                    return None

                bpy.app.timers.register(_fail, first_interval=0.0)

        threading.Thread(target=_bg_download, daemon=True).start()
        return True


# ---------------------------------------------------------------------------
# Enqueue helper
# ---------------------------------------------------------------------------


def enqueue_imagegen_for_recon(
    *,
    prompt: str,
    stored_prompt: str = "",
    recon_params: dict,
    sidebar_available: bool = True,
    on_error: Optional[Callable[[str], None]] = None,
) -> Optional[_SceneReconImageGenJob]:
    """Enqueue an imagegen job that chains into scene reconstruction.

    Args:
        prompt: User-visible prompt (used for label).
        stored_prompt: Full prompt with suffix (sent to backend).
        recon_params: kwargs dict forwarded to ``submit_recon_job``.
        sidebar_available: Whether sidebar_tab should be resolved on completion.
        on_error: Called if the imagegen job fails at any lifecycle stage.

    Returns:
        The enqueued job, or None if dedup rejected it.
    """
    effective_prompt = stored_prompt or prompt
    payload = {
        "prompt": effective_prompt,
        "params": {
            "style": "none",
            "aspect_ratio": "4:3",
            "resolution": "1K",
            "number_of_images": 1,
        },
    }

    job = _SceneReconImageGenJob(
        feature_key=FEATURE_IMAGEGEN,
        label=f"SceneRecon: {prompt[:40]}",
        display_label=prompt[:40],
        job_type="image_gen",
        model="pro",
        payload=payload,
        fail_message=n_("Image generation failed"),
        name_prefix="imagegen",
        prompt_text=effective_prompt,
        _stored_prompt=effective_prompt,
        _recon_params=recon_params,
        _sidebar_available=sidebar_available,
    )
    queue = get_queue(FEATURE_IMAGEGEN)
    if not queue.submit(job):
        logger.warning(
            "[SceneRecon] duplicate imagegen job rejected: %s", job.label,
        )
        return None

    _watch_for_failure(job.id, on_error)

    return job


# ---------------------------------------------------------------------------
# Failure watcher
# ---------------------------------------------------------------------------


def _watch_for_failure(
    job_id: str, on_error: Optional[Callable[[str], None]],
) -> None:
    """Release prompt progress on cancellation or report an image failure."""
    queue = get_queue(FEATURE_IMAGEGEN)

    def _listener(q):
        for j in q.snapshot():
            if j.id != job_id or j.state not in TERMINAL_STATES:
                continue
            q.remove_listener(_listener)
            if j.state == JobState.FAILED and on_error:
                on_error(j.error or n_("Image generation failed"))
            elif j.state == JobState.CANCELLED:
                from .generate_progress import reset_progress
                from .scene_recon_queue import _update_tab_status

                scene = job_scene(j)
                if scene is not None:
                    prompts = [job for job in q.snapshot() if isinstance(job, _SceneReconImageGenJob)]
                    if any(job.state not in TERMINAL_STATES and job_scene(job) == scene
                           for job in prompts + get_queue(FEATURE_SCENE_RECON).snapshot()):
                        return
                    scene.mixie_scene_recon_error = j.error or n_("Cancelled")
                    scene.mixie_scene_recon_is_generating = False
                    _update_tab_status(j)
                    if not bpy.context.scene.mixie_scene_recon_is_generating:
                        reset_progress("scene_recon")
            return

    queue.add_listener(_listener)
