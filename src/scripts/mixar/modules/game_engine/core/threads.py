# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Starting one of the engine's own background jobs without raising.

A publish, a zip export and the pruning of old builds each run once, on a
thread of their own, after something the user or the agent did. (The shared
workers of ``common.utils.threads`` are for periodic refreshes.)
``Thread.start()`` raises ``RuntimeError: can't start new thread`` when the
process cannot get another OS thread; callers treat ``False`` as "not started".
"""

import threading

from mixar.config.logging_config import get_logger

_logger = get_logger(__name__)


def start_daemon_thread(target, *, name: str, args: tuple = ()) -> bool:
    """Start ``target(*args)`` on a daemon thread; ``False`` if it could not start."""
    try:
        threading.Thread(target=target, args=args, daemon=True, name=name).start()
    except RuntimeError as exc:
        _logger.warning("Could not start background thread %s: %s", name, exc)
        return False
    return True
