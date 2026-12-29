# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Socket-to-GUI handoff. Only install, stop and drain run in Blender."""
from collections import deque
import threading
import time
from types import BuiltinFunctionType

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)
_lock = threading.Lock()
_callbacks = deque()
_signal = None


def install():
    global _signal
    import bpy
    if _signal is not None:
        return
    install_native = getattr(bpy.app.timers, "_mixar_inbox_install", None)
    if isinstance(install_native, BuiltinFunctionType):
        _signal = install_native(_drain)
    else:
        # Python overlay running on a pre-inbox binary.
        bpy.app.timers.register(_drain, first_interval=0.05, persistent=True)
        _signal = _fallback


def _fallback():
    pass


def stop():
    global _signal
    import bpy
    with _lock:
        signal, _signal = _signal, None
    clear()
    if signal is _fallback:
        if bpy.app.timers.is_registered(_drain):
            bpy.app.timers.unregister(_drain)
    elif signal is not None:
        bpy.app.timers._mixar_inbox_remove()


def clear():
    global _callbacks
    with _lock:
        old, _callbacks = _callbacks, deque()
    old.clear()  # never release user closures under the queue lock


def installed():
    with _lock:
        return _signal is not None


def post(fn):
    """Worker-safe. Signal is a prebound atomic store with no Blender API calls."""
    with _lock:
        if _signal is None:
            return False
        _callbacks.append(fn)
        _signal()
        return True


def _drain():
    deadline = time.monotonic() + 0.004
    for _ in range(64):
        with _lock:
            if not _callbacks:
                return 0.05
            fn = _callbacks.popleft()
        try:
            fn()
        except Exception:
            logger.exception("Main-thread delivery failed")
        del fn
        if time.monotonic() >= deadline:
            break
    with _lock:
        if _callbacks and _signal:
            _signal()
    return 0.01


def iteration():
    """Only the GUI has a running WM_main. Zero is also used by headless tests."""
    try:
        import aud
        value = aud._mixar_main_loop_iteration()
        return value if isinstance(value, int) and value > 0 else None
    except (ImportError, AttributeError):
        return None


def schedule(fn):
    """Post from a worker or defer to the next timer pass on main."""
    if threading.current_thread() is not threading.main_thread():
        return post(fn)
    import bpy

    def _wrapper():
        try:
            fn()
        except Exception as e:
            logger.warning(f"run_on_main_thread: callback raised: {e}")
        return None  # Return None to prevent rescheduling
    try:
        bpy.app.timers.register(_wrapper, first_interval=0.0)
        return True
    except Exception as e:
        logger.warning(f"run_on_main_thread: failed to register timer: {e}")
        return False
