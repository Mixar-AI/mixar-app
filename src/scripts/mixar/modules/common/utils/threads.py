# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Periodic probes share daemon workers started during bootstrap.

A timer only enqueues work. Starting a thread there would wait for its
first Python instruction. No timer may restart the pool during shutdown.
"""

from functools import partial

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)
_pool = None


def start_refresh_workers():
    global _pool
    if _pool is not None:
        return
    from ..api.core.worker_pool import HTTPWorkerPool

    pool = HTTPWorkerPool(5, name="MixarRefresh")
    try:
        pool.prestart()
    except RuntimeError:
        pool.shutdown()
        raise
    _pool = pool


def stop_refresh_workers():
    global _pool
    pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown(wait=False)


def submit_refresh(target, *args):
    """Return a future, or None when the caller should retry on its next tick."""
    pool = _pool
    if pool is None:
        return None
    try:
        return pool.submit(partial(target, *args))
    except RuntimeError as exc:
        logger.debug("Refresh unavailable: %s", exc)
        return None
