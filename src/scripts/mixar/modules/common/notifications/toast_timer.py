# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Toast Timer

Manages the bpy.app.timers callback that drives toast expiry and
viewport redraws. The timer self-stops when no toasts remain and
is restarted by NotificationStore.push().
"""

import threading
from typing import Optional

import bpy
from bpy.app.handlers import persistent

from .constants import (
    ANIMATION_INTERVAL,
    FADE_DURATION_MS,
    TIMER_INTERVAL,
    TOASTS_VISIBLE_WM_PROP,
)

_wake = threading.Event()
_last_visible = ()


def _set_toasts_visible_flag(visible: bool) -> None:
    """Mirror toast visibility into a WM ID property.

    Read by the C++ UI handler (view3d_toast_click.cc) to gate MOUSEMOVE
    forwarding for hover highlights — keeps the per-mousemove cost at zero
    when no toasts are on screen.
    """
    try:
        for wm in bpy.data.window_managers:
            wm[TOASTS_VISIBLE_WM_PROP] = 1 if visible else 0
    except Exception:
        pass


def _tag_redraw_view3d() -> None:
    """Coalesce changes for the compositor after this pass's timers."""
    try:
        bpy.context.window_manager["mixar_view3d_overlay_dirty"] = 1
    except Exception:
        pass


def _toast_tick() -> Optional[float]:
    """Timer callback — expire old toasts and request viewport redraws.

    Returns TIMER_INTERVAL to keep running while toasts exist,
    or None to self-stop when the queue is empty.
    """
    global _last_visible

    from .store import get_notification_store
    store = get_notification_store()

    remaining = store.expire_old()

    if remaining > 0:
        visible = store.get_visible()
        # Wake at the next fade boundary, then paint every frame only while
        # fading. Expiry polling must not quantize a short dissolve to 1–2 frames.
        fades_in = [item.remaining_ms - FADE_DURATION_MS
                    for item in visible if not item.is_sticky]
        signature = tuple((item.id, item.created_at) for item in visible)
        if signature != _last_visible or any(ms <= 0 for ms in fades_in):
            _tag_redraw_view3d()
            _last_visible = signature
        if not fades_in:
            return TIMER_INTERVAL * 5
        until_fade = min(fades_in) / 1000.0
        return max(ANIMATION_INTERVAL, min(TIMER_INTERVAL, until_fade))

    _last_visible = ()
    # No more toasts — stop the timer and remove the draw handler
    _set_toasts_visible_flag(False)

    from .toast_renderer import remove_draw_handler
    remove_draw_handler()

    # One final redraw to clear the last frame
    _tag_redraw_view3d()
    return None


@persistent
def _resume_after_load(*_args) -> None:
    """A file load (open, revert, checkpoint restore) drops non-persistent timers
    and replaces the WindowManager, taking the WM visibility flag with it. A toast
    still in the store kept drawing but never expired, and the C++ click gate read
    the missing flag as "no toasts": clicks on its buttons fell through to the
    viewport. Restart the machinery for any toast that survived the load."""
    global _last_visible
    _last_visible = ()
    try:
        from .store import get_notification_store
        from .toast_renderer import remove_draw_handler
        remove_draw_handler()  # Region addresses may be reused by the new screens.
        if get_notification_store().get_visible():
            ensure_toast_timer_running()
        else:
            _set_toasts_visible_flag(False)
    except Exception:
        pass


def _install_load_handler() -> None:
    try:
        if _resume_after_load not in bpy.app.handlers.load_post:
            bpy.app.handlers.load_post.append(_resume_after_load)
    except Exception:
        pass


def request_toast_wakeup() -> None:
    """Producers on other threads never register a Blender timer."""
    _wake.set()


def drain_toast_wakeup() -> None:
    """Called by the existing persistent UI heartbeat, including after loads."""
    if not _wake.is_set():
        return
    _wake.clear()
    from . import tour_defer
    if tour_defer.deferred_count():
        tour_defer._ensure_poll_on_main()
    from .store import get_notification_store
    store = get_notification_store()
    if store.expire_old():
        ensure_toast_timer_running()


def _start_on_main() -> None:
    """Deferred setup that runs on the main thread."""
    from .toast_renderer import install_draw_handler
    install_draw_handler()
    _set_toasts_visible_flag(True)

    # A new short-lived toast may interrupt a sticky toast's long sleep.
    if bpy.app.timers.is_registered(_toast_tick):
        bpy.app.timers.unregister(_toast_tick)
    interval = _toast_tick()
    if interval is not None:
        bpy.app.timers.register(_toast_tick, first_interval=interval)


def ensure_toast_timer_running() -> None:
    """Check after a push. Worker pushes use the main-thread heartbeat."""
    if threading.current_thread() is not threading.main_thread():
        request_toast_wakeup()
        return

    _install_load_handler()
    if not bpy.app.timers.is_registered(_start_on_main):
        bpy.app.timers.register(_start_on_main, first_interval=0)


def cleanup_toast_timer(app_exit: bool = False) -> None:
    """Unregister the timer and draw handler, and clear all notifications.

    ``app_exit=True`` marks the atexit path: Python finalizes AFTER
    ``BKE_blender_free()`` (see WM_exit_ex), so ``bpy.data`` and the
    spacetype draw-handler registries are already freed — writing the WM
    visibility flag or removing the draw handler there is a use-after-free
    segfault, and neither matters for a dying process. Only silence the
    timer and drop the pure-Python store.
    """
    global _last_visible
    _last_visible = ()
    _wake.clear()
    if not app_exit:
        for callback in (_start_on_main, _toast_tick):
            if bpy.app.timers.is_registered(callback):
                bpy.app.timers.unregister(callback)
        if _resume_after_load in bpy.app.handlers.load_post:
            bpy.app.handlers.load_post.remove(_resume_after_load)
        _set_toasts_visible_flag(False)

        from .toast_renderer import remove_draw_handler
        remove_draw_handler()

    from .store import get_notification_store
    get_notification_store().reset()
