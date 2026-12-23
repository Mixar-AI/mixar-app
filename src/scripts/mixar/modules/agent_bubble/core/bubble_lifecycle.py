# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Bubble window lifecycle helpers.

Window detection, closing restored windows, load handlers, and
the _load_autoshow_tick retry loop.
"""

from contextlib import nullcontext

import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.utils.sign_in import sign_in_holds_autoshow
from mixar.modules.agent_bubble.core import pill_icons
from mixar.modules.agent_bubble.core.bubble_state import (
    LOAD_AUTOSHOW_RETRY_LIMIT,
)
from . import bubble_state as _st
from .bubble_windows import is_agent_bubble_window  # noqa: F401  (re-exported)

logger = get_logger(__name__)


def _is_app_exiting() -> bool:
    """Best-effort check for Blender shutting down.

    Blender has no ``bpy.app.is_quitting`` flag, so we probe the window
    manager instead.  If it is gone, unreachable, or empty the app is
    tearing down and no window operations should be attempted.
    """
    try:
        wm = bpy.context.window_manager
        if wm is None or not wm.windows:
            return True
    except Exception:  # noqa: BLE001
        return True
    return False


def has_agent_bubble_windows() -> bool:
    """Return True when any runtime/saved AGENT_BUBBLE window exists."""
    return any(
        is_agent_bubble_window(window)
        for window in bpy.context.window_manager.windows
    )


def close_restored_agent_bubble_windows() -> int:
    """Close AGENT_BUBBLE windows restored from saved .mixar files.

    Returns the number of windows closed.
    """
    wm = bpy.context.window_manager
    # Even an empty bpy.ops purge syncs the view layers and evaluates dirty
    # graphs before and after exec. Native file reads normally stripped them.
    if not has_agent_bubble_windows():
        return 0

    native_purge = getattr(
        getattr(bpy.ops, "mixar", None),
        "agent_bubble_purge_windows",
        None,
    )
    if native_purge is not None:
        try:
            result = native_purge()
            if 'CANCELLED' not in result and not any(
                is_agent_bubble_window(window) for window in wm.windows
            ):
                return 1
            logger.warning("agent_bubble: native purge left bubble windows behind")
        except Exception as e:  # noqa: BLE001
            logger.warning("agent_bubble: native purge failed, falling back: %s", e)

    closed = 0
    for window in list(wm.windows):
        if not is_agent_bubble_window(window):
            continue

        try:
            # Non-None: is_agent_bubble_window() just found a bubble area on it.
            screen = window.screen
            area = next(
                (area for area in screen.areas if area.type == 'AGENT_BUBBLE'),
                None,
            )
            region = None
            if area is not None:
                region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                if region is None and area.regions:
                    region = area.regions[0]

            override = {"window": window, "screen": screen}
            if area is not None:
                override["area"] = area
            if region is not None:
                override["region"] = region

            with bpy.context.temp_override(**override):
                result = bpy.ops.wm.window_close()
            if 'CANCELLED' not in result:
                closed += 1
        except Exception as e:  # noqa: BLE001
            logger.warning("agent_bubble: failed to close restored bubble window: %s", e)

    return closed


_LOAD_REQUEST = "mixar_bubble_after_load"


def _request_native_pill():
    """Return True while the native timer handoff owns this attempt."""
    from .bubble_autoshow import find_target_context

    target = find_target_context()
    if target is None:
        return False
    uid = getattr(target[0].screen, "session_uid", None)
    if not isinstance(uid, int) or not 0 < uid < 2**31:
        return False
    wm = bpy.context.window_manager
    if wm.get(_LOAD_REQUEST) == -1:
        _st.window_unavailable = True
        logger.warning("agent_bubble: native window unavailable after file load")
        return True
    wm[_LOAD_REQUEST] = uid
    return True


def reset_restored_bubbles_after_load():
    """Keep the live UI on a data-only read. Native reads strip saved windows."""
    if _is_app_exiting():
        return None

    # Import from the actual definition site, not bootstrap (avoids circular ref).
    from mixar.modules.agent_bubble.core.bubble_autoshow import autoshow_bubble

    if bpy.app.timers.is_registered(autoshow_bubble):
        bpy.app.timers.unregister(autoshow_bubble)
    wm = bpy.context.window_manager
    if wm.get(_LOAD_REQUEST):
        wm[_LOAD_REQUEST] = 0
    from ..ui.operators.generations_pump import arm_if_active
    arm_if_active(wm)
    pill_icons.refresh()
    _st.load_autoshow_attempts = 0
    # A failed window may have been transient (locked or remote session,
    # driver reset): each file load tries once more, without a dialog.
    _st.window_unavailable = False
    if has_agent_bubble_windows():
        return None
    if not bpy.app.timers.is_registered(load_autoshow_tick):
        bpy.app.timers.register(load_autoshow_tick, first_interval=0.1)
    return None


_load_autoshow_in_progress = False


def load_autoshow_tick():
    """Retry opening a clean bubble after loading an existing .mixar file."""
    global _load_autoshow_in_progress
    if _load_autoshow_in_progress:
        return 0.3
    _load_autoshow_in_progress = True
    try:
        return _load_autoshow_tick_inner()
    finally:
        _load_autoshow_in_progress = False


def _load_autoshow_tick_inner():
    if _is_app_exiting():
        _st.load_autoshow_attempts = 0
        return None

    if has_agent_bubble_windows():
        # The workspace autoshow or the user won the race.
        _st.load_autoshow_attempts = 0
        return None

    if sign_in_holds_autoshow():
        # The user is in the browser for a sign-in: the bubble window must
        # not come up over it. Not an attempt — poll until Mixar is active.
        return 0.3

    from mixar.modules.agent_bubble.core.bubble_autoshow import try_invoke_bubble as _try_invoke_bubble

    _st.load_autoshow_attempts += 1

    try:
        from mixar.bootstrap import splash_menu
        if splash_menu.is_splash_visible():
            _st.load_autoshow_attempts -= 1
            return 0.3
    except Exception:  # noqa: BLE001
        pass

    if _st.window_unavailable:
        return None
    if _request_native_pill():
        if _st.window_unavailable or _st.load_autoshow_attempts >= LOAD_AUTOSHOW_RETRY_LIMIT:
            bpy.context.window_manager[_LOAD_REQUEST] = 0
            _st.load_autoshow_attempts = 0
            return None
        return 0.25

    # The resting state is the floating pill — the full island only ever
    # appears from a hover/click, never as the first thing on screen.
    if _try_invoke_bubble(start_minimised=True):
        logger.info(
            "agent_bubble: shown after file load on attempt %d",
            _st.load_autoshow_attempts,
        )
        _st.load_autoshow_attempts = 0
        return None

    if _st.window_unavailable:
        # try_invoke_bubble logged why; nothing to retry.
        _st.load_autoshow_attempts = 0
        return None

    if _st.load_autoshow_attempts >= LOAD_AUTOSHOW_RETRY_LIMIT:
        logger.warning(
            "agent_bubble: file-load autoshow gave up after %d attempts",
            _st.load_autoshow_attempts,
        )
        _st.load_autoshow_attempts = 0
        return None

    return 0.25


def keep_windows_for_snapshot():
    """Compatibility for checkpoint/render callers. All writers exclude
    runtime windows and their private layouts and screens in wm_files.cc.
    Only a file *read* needs prepare_file_read_window's synchronous purge.
    """
    return nullcontext()
