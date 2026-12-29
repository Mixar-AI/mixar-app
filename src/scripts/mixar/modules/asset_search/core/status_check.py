# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Deferred startup status check for the embedding service."""

import threading
import bpy

from mixar.config.config import get_server_url
from mixar.config.logging_config import get_logger
from mixar.modules.asset_search.constants import ASSET_STATUS_ENDPOINT
from mixar.modules.common.api.client import HTTPClient
from mixar.modules.common.i18n import n_

logger = get_logger(__name__)

_auto_check_thread = None
_auto_check_result = None


def _auto_check_status():
    """Background thread: GET /api/v1/asset-search/status via backend."""
    from mixar.modules.auth.core.auth import get_access_token

    global _auto_check_result
    try:
        # Skip if user is not logged in (no auth token available)
        token = get_access_token()
        if not token:
            logger.debug("[Asset Search] Skipping auto-check: not logged in")
            _auto_check_result = {"success": False}
            return

        client = HTTPClient(base_url=get_server_url())
        resp = client.get(
            ASSET_STATUS_ENDPOINT,
            timeout=5,
            raise_for_status=False,
        )

        if not resp.success:
            _auto_check_result = {"success": False}
            return

        data = resp.data or {}
        inner = data.get("data", data)
        _auto_check_result = {
            "success": True,
            "has_embeddings": inner.get("has_embeddings", False),
            "stored_asset_count": inner.get("stored_asset_count", 0),
        }
    except Exception:
        _auto_check_result = {"success": False}


def _auto_check_poll():
    """Timer: poll thread completion, apply results to scene state."""
    global _auto_check_thread, _auto_check_result

    if _auto_check_thread and _auto_check_thread.is_alive():
        return 0.5  # keep polling

    state = getattr(bpy.context.scene, 'mixie_asset_training', None)
    if state is None:
        return None

    if _auto_check_result and _auto_check_result.get("success"):
        if state.has_model != _auto_check_result["has_embeddings"]:
            state.has_model = _auto_check_result["has_embeddings"]
        if not state.has_model:
            if not state.needs_retraining:
                state.needs_retraining = True
            message = n_("No trained model found. Please train first.")
            if state.retraining_message != message:
                state.retraining_message = message

    _auto_check_thread = None
    _auto_check_result = None

    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'FILE_BROWSER':
                area.tag_redraw()
    return None  # stop polling


def _start_auto_check():
    """Deferred startup: launch thread + register poll timer."""
    global _auto_check_thread

    state = getattr(bpy.context.scene, 'mixie_asset_training', None)
    if state and state.is_refreshing:
        return None

    if _auto_check_thread and _auto_check_thread.is_alive():
        return None

    _auto_check_thread = threading.Thread(
        target=_auto_check_status, daemon=True,
    )
    _auto_check_thread.start()
    bpy.app.timers.register(_auto_check_poll, first_interval=0.5)
    return None  # one-shot
