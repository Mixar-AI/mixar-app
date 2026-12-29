# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Scenes beat rings a scene tab and the "+" of the scene tab rail, which
live in the rail's own left region (RGN_TYPE_NAV_BAR, Python
``NAVIGATION_BAR``), not in the View3D WINDOW region. The tour must register a
POST_PIXEL handler there, and the rail's native draw must run that region's
handlers."""

from pathlib import Path

from mixar.modules.onboarding.core.tour import session_lifecycle

REPO = Path(__file__).resolve().parents[2]
RAIL_DRAW = REPO / "src/source/blender/editors/space_view3d/view3d_scenes_rail.cc"


def test_tour_draws_over_the_scene_tab_rail_region():
    assert ("SpaceView3D", "NAVIGATION_BAR") in session_lifecycle.DRAW_TARGETS


def test_rail_region_runs_post_pixel_handlers():
    src = RAIL_DRAW.read_text()
    assert "ED_region_draw_cb_draw(C, region, REGION_DRAW_POST_PIXEL);" in src
