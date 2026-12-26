# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Mixar colors for Feedback. Resolve on the UI thread, never in an image worker."""
from types import SimpleNamespace

import bpy


# Match interface_mixar_theme.cc for preferences saved before these slots existed.
_DEFAULTS = {
    "toolbar_background": (30, 30, 30),
    "toolbar_border": (63, 67, 66),
    "toolbar_primary": (38, 69, 21),
    "toolbar_primary_border": (47, 89, 47),
    "toolbar_selected": (47, 89, 47),
    "toolbar_text": (226, 226, 226),
    "toolbar_muted": (109, 111, 108),
    "panel": (38, 38, 38),
    "control": (51, 54, 53),
    "text_strong": (244, 245, 243),
    "text_secondary": (168, 173, 168),
    "focus": (127, 155, 120),
    "danger": (224, 72, 72),
}
_FALLBACK = {name: (r/255, g/255, b/255, 1.0) for name, (r, g, b) in _DEFAULTS.items()}


def _color(ui, name):
    rgba = getattr(ui, "mixar_" + name, None)
    if rgba is not None and len(rgba) == 4:
        value = tuple(rgba)
        if any(value):
            return value
    return _FALLBACK[name]


def palette():
    try:
        ui = bpy.context.preferences.themes[0].user_interface
    except (AttributeError, IndexError, TypeError):
        ui = None
    return SimpleNamespace(**{name: _color(ui, name) for name in _FALLBACK})


def pin_colors():
    """Freeze the saved pin colors in PIL's RGB format before handing off to a worker."""
    colors = palette()
    return tuple(tuple(round(channel * 255) for channel in color[:3])
                 for color in (colors.toolbar_background, colors.text_strong))
