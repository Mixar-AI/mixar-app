# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-owned callback pump for the experimental no-GIL GUI.

Background producers touch only the Python queue. Bootstrap registers the
persistent timer on Main before starting services; callbacks resolve live bpy
state when delivered. This is not the parallel scene-script executor.
"""
import queue
import threading

import bpy
from mixar.config.logging_config import get_logger

try:
    import _bpy
    _enabled = bool(getattr(_bpy, '_mixar_parallel_gui_no_gil', False))
except ImportError:
    _enabled = False

logger = get_logger(__name__)
_callbacks = queue.Queue(maxsize=1024)
_state_lock = threading.Lock()
_active = False


def _main_only():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError('Callback pump lifecycle requires Main')


def _poll():
    _main_only()
    with _state_lock:
        active = _active
    if not active:
        return None
    for _ in range(32):
        try:
            callback = _callbacks.get_nowait()
        except queue.Empty:
            break
        try:
            callback()
        except Exception:
            logger.exception('Main callback failed')
    return 0.02


def start():
    """Called on Main before bootstrap services can submit callbacks."""
    global _active
    _main_only()
    if not _enabled:
        return
    with _state_lock:
        if _active:
            return
    bpy.app.timers.register(_poll, first_interval=0.0, persistent=True)
    with _state_lock:
        _active = True


def submit(callback):
    """Schedule one callback; reject stopped/full queues without dropping work."""
    if not callable(callback):
        raise TypeError('Main callback must be callable')
    if not _enabled:
        bpy.app.timers.register(callback, first_interval=0.0)
        return
    with _state_lock:
        if not _active:
            raise RuntimeError('Main callback pump is not running')
        _callbacks.put_nowait(callback)


def stop():
    """Main shutdown discards queued callbacks before Python teardown."""
    global _active
    _main_only()
    if not _enabled:
        return
    with _state_lock:
        _active = False
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    discarded = []
    while True:
        try:
            discarded.append(_callbacks.get_nowait())
        except queue.Empty:
            break
    # Release callable captures outside the queue/state locks.
    discarded.clear()
