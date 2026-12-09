# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A "My Cameras" row looks clickable only when its pick operator would run (#2048).

The row is painted (label + live ramp) under an invisible operator button.
With `mixar.director_pick_camera` unregistered the button was disabled, but
the row still painted bright and highlighted, so it offered a click that did
nothing (harness CINE-12). The painter now asks the operator's registration
and poll once per draw and greys the row the same way when it is unavailable.

Source-level: the surface is C++ and this suite does not build it. The
running-app proof is harness case CINE-12.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CAMERAS = (
    ROOT / "src/source/blender/editors/space_view3d/view3d_director_cinema_cameras.cc"
).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_availability_is_registration_and_poll():
    flat = _flat(CAMERAS)
    assert 'WM_operatortype_find("MIXAR_OT_director_pick_camera", true)' in flat
    assert (
        "const bool pickable = pick_ot != nullptr && WM_operator_poll_context("
        in flat
    )


def test_unavailable_row_paints_greyed():
    flat = _flat(CAMERAS)
    # No live ramp and the dim label when the pick operator cannot run.
    assert "if (active && pickable) {" in flat
    assert "active && pickable ? value_col : dim_col" in flat


def test_button_state_matches_the_paint():
    flat = _flat(CAMERAS)
    assert "director_overlay_disable_button(but, !pickable);" in flat


def test_availability_is_computed_once_before_the_rows():
    assert CAMERAS.index("const bool pickable") < CAMERAS.index(
        "for (int slot = 0; slot < visible_rows; slot++)"
    )
