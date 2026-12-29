# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Private previews for the Python header, independent of Main and disk."""

from functools import lru_cache
import time

import bpy

from mixar.config.logging_config import get_logger

_logger = get_logger(__name__)

# Visual tuning to roughly match the Figma chips. Values are linear-light
# (Blender's pixels[] is float-linear).
_PILL_GREEN = (0.30, 0.85, 0.45)
_PILL_GREY = (0.45, 0.45, 0.50)
_PILL_YELLOW = (1.00, 0.74, 0.18)
# macOS-style "close" red — slightly darker than pure red so it sits
# alongside the yellow + green traffic lights without screaming.
_PILL_BLUE = (0.25, 0.55, 1.00)
_PILL_RED = (1.00, 0.36, 0.34)

# Palette: name → linear-light RGB triple.
_PILL_PALETTE = {
    "green": _PILL_GREEN,
    "grey": _PILL_GREY,
    "blue": _PILL_BLUE,
    "yellow": _PILL_YELLOW,
    "red": _PILL_RED,
}

# "Running" label animation: trailing dots cycle through 4 states on a
# ~2 s period so users see the agent is actively working. The dot icon
# itself stays static — animating the icon was too distracting.
_PULSE_PERIOD_S = 2.0
_PULSE_TEXT_STATES = 4


# bpy.utils.previews collection — populated by register(), torn down
# by unregister(). Also cached so subsequent get_pill_icon_id_named
# calls don't have to look it up.
_pcoll = None


@lru_cache(maxsize=len(_PILL_PALETTE))
def _make_circle_pixels(color_rgb, size: int = 32):
    """Premultiplied display RGB for preview pixels (no Image datablock)."""
    def srgb(x):
        return 12.92 * x if x <= .0031308 else 1.055 * x ** (1 / 2.4) - .055

    cx = (size - 1) * 0.5
    cy = (size - 1) * 0.5
    radius = (size * 0.5) - 2.0
    pixels = []
    r, g, b = map(srgb, color_rgb)
    for y in range(size):
        for x in range(size):
            dx = x - cx
            dy = y - cy
            dist = (dx * dx + dy * dy) ** 0.5
            if dist <= radius - 0.5:
                alpha = 1.0
            elif dist <= radius + 0.5:
                alpha = max(0.0, radius + 0.5 - dist)
            else:
                alpha = 0.0
            pixels.extend([alpha * r, alpha * g, alpha * b, alpha])
    return pixels


def get_pill_icon_id(running: bool) -> int:
    """Return the icon_id for the green (running) or grey (idle) pill."""
    return get_pill_icon_id_named("green" if running else "grey")


def get_pill_icon_id_named(color_name: str) -> int:
    """Return the icon_id for any palette pill colour."""
    global _pcoll
    if _pcoll is None or color_name not in _pcoll:
        return 0
    return _pcoll[color_name].icon_id


def get_running_text_suffix() -> str:
    """Trailing-dot animation for the "Running" label. Right-padded
    with spaces so the label's rendered width stays constant —
    otherwise the centred pill would jiggle horizontally each cycle."""
    phase = (time.monotonic() % _PULSE_PERIOD_S) / _PULSE_PERIOD_S
    step = int(phase * _PULSE_TEXT_STATES) % _PULSE_TEXT_STATES
    max_dots = _PULSE_TEXT_STATES - 1
    return ("." * step).ljust(max_dots)


def register():
    global _pcoll
    if _pcoll is not None:
        return
    from bpy.utils import previews
    _pcoll = previews.new()
    for name, color in _PILL_PALETTE.items():
        try:
            icon = _pcoll.new(name)
            icon.icon_size = (32, 32)
            icon.icon_pixels_float = _make_circle_pixels(color)
        except Exception as exc:
            _logger.warning("agent_bubble: pill preview failed (%s): %s", name, exc)
    from mixar.modules.common.utils.platform_utils import tag_islands
    tag_islands(bpy.context.window_manager)


def unregister():
    """Remove the previews collection on Mixar teardown."""
    global _pcoll
    if _pcoll is not None:
        try:
            bpy.utils.previews.remove(_pcoll)
        except Exception as e:  # noqa: BLE001 — defensive on shutdown
            _logger.warning("agent_bubble: previews.remove failed: %s", e)
        _pcoll = None


def refresh():
    """Rebuild preview icons after file load.

    Blender can invalidate preview/icon backing data across .mixar loads while
    the Python module globals survive. Force a clean preview collection so the
    status pill uses the same custom coloured dots as a fresh launch.
    """
    unregister()
    register()
