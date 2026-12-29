# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Feedback follows Mixar's current theme without reading bpy on image workers."""
from types import SimpleNamespace as NS

from mixar.modules.scribble_mark.core import feedback_theme as theme


def _prefs(monkeypatch, **colors):
    ui = NS(**colors)
    monkeypatch.setattr(theme.bpy, "context", NS(preferences=NS(themes=[NS(user_interface=ui)])))
    return ui


def test_toolbar_tracks_theme_edits_and_falls_back_for_old_preferences(monkeypatch):
    ui = _prefs(monkeypatch, mixar_toolbar_primary=(0, 0, 0, 0))
    defaults = theme.palette()
    assert defaults.toolbar_background == (30/255, 30/255, 30/255, 1)
    assert defaults.toolbar_primary == (38/255, 69/255, 21/255, 1)
    ui.mixar_toolbar_primary = (.32, .28, .73, 1)
    ui.mixar_toolbar_text = (0, 0, 0, 1)
    assert theme.palette().toolbar_primary == ui.mixar_toolbar_primary
    assert theme.palette().toolbar_text == (0, 0, 0, 1)


def test_photo_pins_freeze_only_rgb_bytes(monkeypatch):
    ui = _prefs(monkeypatch, mixar_toolbar_background=(.2, .4, .6, 1),
                mixar_text_strong=(1, 1, 1, 1))
    colors = theme.pin_colors()
    ui.mixar_toolbar_background = (.6, .4, .2, 1)
    assert colors == ((51, 102, 153), (255, 255, 255))
    assert theme.pin_colors()[0] == (153, 102, 51)
