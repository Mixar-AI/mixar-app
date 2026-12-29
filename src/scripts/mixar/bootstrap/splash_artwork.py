# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Select cached art before the native splash opens, then revalidate once per GUI launch."""

import os

import bpy
import requests

from mixar.config.config import get_config, get_server_url
from mixar.config.logging_config import get_logger
from mixar.modules.common.api.client_version import client_version_headers
from mixar.modules.common.i18n import ui_locale
from mixar.modules.common.network import classify_network_error, log_network_failure
from mixar.modules.common.updates.constants import SPLASH_ENDPOINT, SPLASH_ENV, SPLASH_MAX_BYTES
from mixar.modules.common.updates.core.splash import cache_path, refresh
from mixar.modules.common.utils.threads import submit_refresh

logger = get_logger(__name__)
_selected = None
_pending = None


def _select(path):
    """Only touch an override installed by this module. Project/template art wins natively."""
    global _selected
    if os.environ.get(SPLASH_ENV) != _selected:
        return
    if path is None:
        os.environ.pop(SPLASH_ENV, None)
        _selected = None
    else:
        _selected = str(path)
        os.environ[SPLASH_ENV] = _selected


def _complete():
    global _pending
    if _pending is None:
        return None
    server, path, future = _pending
    if not future.done():
        return 0.25
    _pending = None
    try:
        use_cache = future.result()
        if use_cache is not None:
            _select(path if use_cache else None)
    except requests.exceptions.RequestException as exc:
        failure = classify_network_error(exc, server + SPLASH_ENDPOINT)
        log_network_failure(logger, failure, "Splash artwork")
    except Exception as exc:
        logger.warning("Keeping existing splash artwork: %s", exc)
    return None


def register():
    global _pending
    if bpy.app.background or SPLASH_ENV in os.environ or _pending is not None:
        return
    try:
        config = get_config()
        if config.get("updates", {}).get("channel", "stable") not in {"stable", "beta"}:
            return
        server = get_server_url().rstrip("/")
        directory = bpy.utils.user_resource("DATAFILES", path="mixar")
        if not server or not directory:
            return
        path = cache_path(directory, server)
        if path.is_file() and 0 < path.stat().st_size <= SPLASH_MAX_BYTES:
            _select(path)
        # Mixar services run with Blender's stock extensions preference off.
        # Respect an explicit --offline-mode launch.
        if bpy.app.online_access_override and not bpy.app.online_access:
            return
        headers = {
            **client_version_headers(),
            "X-Mixar-Locale": ui_locale(),
            "x-telemetry-consent": "1" if config.get("share_usage_data", True) else "0",
        }
        future = submit_refresh(refresh, server, path, headers)
        if future is not None:
            _pending = server, path, future
            bpy.app.timers.register(_complete, first_interval=0.25, persistent=True)
    except Exception as exc:
        logger.warning("Skipping splash refresh: %s", exc)


def unregister():
    global _pending
    if bpy.app.timers.is_registered(_complete):
        bpy.app.timers.unregister(_complete)
    if _pending is not None:
        _pending[2].cancel()
        _pending = None
    _select(None)
