# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Polls auth state while any FeatureQueue is paused on AuthenticationError.

Resumes paused jobs (resets them to PENDING and re-pumps) once a token
becomes available again.
"""

from concurrent.futures import Future
import threading

import bpy

from mixar.config.logging_config import get_logger

from ..constants import AUTH_RETRY_INTERVAL_S, LOG_PREFIX
from .queue_manager import all_queues

logger = get_logger(__name__)

_pending = None


def ensure_auth_watcher() -> None:
    """A file load can discard a nonpersistent timer and replace the queues."""
    global _pending
    if not bpy.app.timers.is_registered(_tick):
        _pending = None
        bpy.app.timers.register(_tick, first_interval=AUTH_RETRY_INTERVAL_S)


def _check(read_token, future):
    # Only credential-store I/O. Keep both RNA and queue objects on main,
    # and never retain a credential in the completion.
    try:
        future.set_result(bool(read_token()))
    except Exception:
        future.set_result(False)


def _tick():
    global _pending
    from mixar.modules.auth.core.auth import get_access_token, try_credential_generation

    paused = [q for q in all_queues() if q.is_auth_paused()]
    if not paused:
        _pending = None
        return None

    if _pending is None:
        with try_credential_generation() as generation:
            if generation is None:
                return AUTH_RETRY_INTERVAL_S
        result = Future()
        try:
            threading.Thread(target=_check, args=(get_access_token, result),
                             name="queue-auth", daemon=True).start()
        except RuntimeError:
            return AUTH_RETRY_INTERVAL_S
        _pending = (generation, result)
        return 0.1

    generation, result = _pending
    if not result.done():
        return 0.1
    _pending = None
    with try_credential_generation() as current:
        if current != generation or not result.result():
            return AUTH_RETRY_INTERVAL_S

    logger.info("%s auth recovered, resuming %d queue(s)", LOG_PREFIX, len(paused))
    for q in paused:
        try:
            q.resume_after_auth()
        except Exception as e:
            logger.warning("%s resume failed for %s: %s", LOG_PREFIX, q.feature_key, e)

    # A synchronous retry may already have paused again during this callback.
    return AUTH_RETRY_INTERVAL_S if any(q.is_auth_paused() for q in all_queues()) else None
