# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Private queue status previews with no Image datablocks or temporary files.

The one-shot timer prepares icons outside drawing. Until then the UIList
uses a built-in fallback. Running jobs alternate a solid dot with a ring.
"""

from __future__ import annotations

import bpy
from bpy.utils import previews

from mixar.config.logging_config import get_logger
from mixar.modules.common.job_queue.core.job import JobState, RUNNING_STATES

_logger = get_logger(__name__)

_SIZE = 64

# Visible dot occupies 80% of the icon canvas (transparent padding around
# it) — Blender renders preview icons scaled-to-fit the label line height,
# so on-screen this reads ~20% smaller than a canvas-filling dot.
_DOT_FILL_RATIO = 0.8

# Display RGB values from the original 8-bit status icons.
_GREEN = (0.30, 0.85, 0.45)
_GREY = (0.45, 0.45, 0.50)
_RED = (1.00, 0.36, 0.34)

_NAME_GREEN_FILLED = "green_filled"
_NAME_GREEN_RING = "green_ring"
_NAME_GREY_FILLED = "grey_filled"
_NAME_RED_FILLED = "red_filled"

_pcoll = None

# ---------------------------------------------------------------------------
# Blink state — running jobs alternate filled ↔ ring on a 500 ms cycle.
# ---------------------------------------------------------------------------

_BLINK_INTERVAL_S = 0.5
_blink_phase = False
_blink_timer_active = False

_RUNNING_STATE_VALUES = frozenset(s.value for s in RUNNING_STATES)


def _build_previews() -> None:
    """Allocate runtime icons only. A user can own any image name in Main."""
    global _pcoll
    if _pcoll is not None:
        return

    import numpy as np

    # Share the antialiased disk across all four icons. The ring is 4 px wide.
    axis = np.arange(_SIZE, dtype=np.float32) - (_SIZE - 1) * 0.5
    distance = np.hypot(axis[:, None], axis)
    radius = (_SIZE * 0.5 - 2.0) * _DOT_FILL_RATIO
    disk = np.clip(radius + 0.5 - distance, 0.0, 1.0)
    ring = disk * np.clip(distance - (radius - 4.0) + 0.5, 0.0, 1.0)
    specs = (
        (_NAME_GREEN_FILLED, _GREEN, disk),
        (_NAME_GREEN_RING, _GREEN, ring),
        (_NAME_GREY_FILLED, _GREY, disk),
        (_NAME_RED_FILLED, _RED, disk),
    )
    pcoll = previews.new()
    for name, color, coverage in specs:
        try:
            icon = pcoll.new(name)
            icon.icon_size = (_SIZE, _SIZE)
            # Blender preview pixels use premultiplied display RGB.
            rgba = np.asarray((*color, 1.0), dtype=np.float32)
            icon.icon_pixels_float.foreach_set((coverage[:, :, None] * rgba).ravel())
        except Exception as exc:
            if name in pcoll:
                del pcoll[name]
            _logger.warning("queue_status_icons: preview failed (%s): %s", name, exc)
    _pcoll = pcoll


def _deferred_register_tick():
    """Timer callback — runs on the main thread, outside of any draw."""
    _build_previews()
    if _pcoll is not None:
        _redraw_queue_areas()
    return None  # don't re-fire


def register() -> None:
    """Schedule preview generation once, outside draw callbacks."""
    if _pcoll is not None:
        return
    if not bpy.app.timers.is_registered(_deferred_register_tick):
        bpy.app.timers.register(_deferred_register_tick, first_interval=1.0, persistent=True)


_STATE_TO_ICON_NAME = {
    JobState.RUNNING_SUBMIT.value: _NAME_GREEN_FILLED,
    JobState.RUNNING_POLL.value: _NAME_GREEN_FILLED,
    JobState.RUNNING_DOWNLOAD.value: _NAME_GREEN_FILLED,
    JobState.SUCCESS.value: _NAME_GREEN_RING,
    JobState.PENDING.value: _NAME_GREY_FILLED,
    JobState.PAUSED_AUTH.value: _NAME_GREY_FILLED,
    JobState.CANCELLED.value: _NAME_GREY_FILLED,
    JobState.FAILED.value: _NAME_RED_FILLED,
}


def get_icon_id(state_value: str) -> int:
    """Return the preview icon_id for a JobState string.

    Safe to call from ``draw_item``: returns 0 while the deferred
    preview generation is still pending, and never mutates ``bpy.data``.
    Callers should fall back to a built-in icon when this returns 0.

    Running states blink — the dot alternates between the filled and
    the ring variant every ``_BLINK_INTERVAL_S`` seconds, driven by
    ``_blink_tick``.
    """
    if _pcoll is None:
        return 0
    if state_value in _RUNNING_STATE_VALUES:
        name = _NAME_GREEN_RING if _blink_phase else _NAME_GREEN_FILLED
    else:
        name = _STATE_TO_ICON_NAME.get(state_value, _NAME_GREY_FILLED)
    entry = _pcoll.get(name)
    return entry.icon_id if entry is not None else 0


# ---------------------------------------------------------------------------
# Blink pump
# ---------------------------------------------------------------------------


def _has_running_jobs() -> bool:
    """Any FeatureQueue with at least one job that still has work to do.

    Deliberately the ACTIVE set (pending + paused included), not just
    RUNNING_*: the pump also drives the Agent Bubble pill's animated label,
    and a job that is queued-but-not-yet-dispatched must not leave the pill
    frozen. The icon mapping is unchanged — only RUNNING_* rows blink.
    """
    try:
        from mixar.modules.common.job_queue.core.queue_manager import (
            ACTIVE_JOB_STATES,
            all_queues,
        )
    except Exception:
        return False
    for q in all_queues():
        for job in q.snapshot():
            if job.state in ACTIVE_JOB_STATES:
                return True
    return False


def _redraw_queue_areas() -> None:
    """Tag every surface that renders queue state so the new phase paints.

    This pump is also the only recurring tick while jobs run, so it drives
    the Agent Bubble pill's "Generating…" dot animation — hence the shared
    surface list (which includes AGENT_BUBBLE) rather than a local one.
    """
    try:
        from mixar.modules.common.job_queue.core.model_io import (
            tag_redraw_queue_surfaces,
        )
        tag_redraw_queue_surfaces()
    except Exception:
        pass


def _blink_tick():
    """Timer callback — flip phase and force redraw while jobs are running."""
    global _blink_phase, _blink_timer_active
    if not _has_running_jobs():
        # No work left — settle on the filled dot and stop the pump so we
        # don't burn redraws once the queue goes idle.
        _blink_phase = False
        _blink_timer_active = False
        _redraw_queue_areas()
        return None
    _blink_phase = not _blink_phase
    _redraw_queue_areas()
    return _BLINK_INTERVAL_S


def start_blink_if_needed() -> None:
    """Kick off the blink timer if there's running work and it isn't already.

    The flag is trusted only when the timer really is registered. It used to
    be trusted on its own, and a file load then froze the queue for the rest
    of the session: Blender drops non-persistent timers on load, but nothing
    cleared the flag, so both restart paths returned here and the pill's
    elapsed clock stayed stuck at whatever it read at load time. The timer is
    persistent now AND the flag is cross-checked, so neither alone can wedge
    it.
    """
    global _blink_timer_active
    if _blink_timer_active and bpy.app.timers.is_registered(_blink_tick):
        return
    if not _has_running_jobs():
        _blink_timer_active = False
        return
    _blink_timer_active = True
    try:
        bpy.app.timers.register(
            _blink_tick, first_interval=_BLINK_INTERVAL_S, persistent=True
        )
    except Exception:
        _blink_timer_active = False


def unregister() -> None:
    """Tear down the previews collection on Mixar shutdown."""
    global _pcoll, _blink_timer_active, _blink_phase
    for cb in (_deferred_register_tick, _blink_tick):
        try:
            if bpy.app.timers.is_registered(cb):
                bpy.app.timers.unregister(cb)
        except Exception:
            pass
    _blink_timer_active = False
    _blink_phase = False
    if _pcoll is not None:
        try:
            previews.remove(_pcoll)
        except Exception as e:
            _logger.warning("queue_status_icons: previews.remove failed: %s", e)
        _pcoll = None
