# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The splash lists fill a two-column grid column-first, ceil(n/2) rows."""

from pathlib import Path
import shutil
import subprocess

import pytest

from mixar.modules.common.utils.ui_utils import two_column_cells


class _Layout:
    def __init__(self):
        self.columns = []
        self.factor = None

    def split(self, factor=0.0):
        self.factor = factor
        return self

    def column(self):
        col = object()
        self.columns.append(col)
        return col


@pytest.mark.parametrize("count, left", [(1, 1), (2, 1), (3, 2), (5, 3), (6, 3)])
def test_cells_fill_left_column_first(count, left):
    layout = _Layout()
    cells = two_column_cells(layout, count)
    assert layout.factor == 0.5
    l_col, r_col = layout.columns
    assert cells == [l_col] * left + [r_col] * (count - left)


def test_no_items_draws_no_grid():
    layout = _Layout()
    assert two_column_cells(layout, 0) == []
    assert layout.columns == []


def test_splash_uses_the_grid_below_the_mode_picker():
    splash = Path("src/scripts/mixar/bootstrap/splash_menu.py").read_text()
    lists = splash[splash.index("def _draw_recent_and_unsaved"):splash.index("class WM_MT_splash")]
    assert "two_column_cells(layout, len(recent))" in lists
    # Unsaved Work heads the lists; Recent Projects follows.
    assert lists.index("draw_splash_unsaved(") < lists.index('"Recent Projects"')
    prompt = Path("src/scripts/mixar/modules/session_recovery/prompt.py").read_text()
    assert "two_column_cells(" in prompt


def test_splash_fits_artwork_after_laying_out_the_menu():
    source = Path("src/source/blender/windowmanager/intern/wm_splash_screen.cc").read_text()
    create = source.split("static ui::Block *wm_block_splash_create", 1)[1]
    assert "WM_window_native_pixel_y" in create
    assert create.index("ui::menutype_draw") < create.index("ui::block_layout_resolve")
    assert create.index("ui::block_layout_resolve") < create.index("wm_splash_draw_artwork")


def test_splash_artwork_keeps_the_splash_width_in_a_short_window():
    """A short window narrows the whole splash to the art, then crops a band of it; it never
    letterboxes a narrowed image inside the full-width splash (the 4.5.6 regression)."""
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("C++ compiler unavailable")
    source = """
#include "wm_splash_artwork.hh"
using blender::wm_splash_image_size;
// A tall window shows the whole image at the splash width.
constexpr auto tall_window = wm_splash_image_size(1672, 941, 896, 600, 650);
static_assert(tall_window.width == 896 && tall_window.height == 504);
static_assert(tall_window.crop_y == 0 && tall_window.crop_height == 941);
// Artwork from the 1280 x 729 Windows replay (#2049), after reserving its menu and margins:
// the whole image, and the splash narrows to its 666 px.
constexpr auto short_window = wm_splash_image_size(1672, 941, 896, 600, 375);
static_assert(short_window.width == 666 && short_window.height == 375);
static_assert(short_window.crop_y == 0 && short_window.crop_height == 941);
// The resized 2x macOS window from the regression report: the splash stops at its 1200 px
// minimum and the art keeps the 762-row band from the logo to the orb.
constexpr auto resized = wm_splash_image_size(1672, 941, 1568, 1200, 547);
static_assert(resized.width == 1200 && resized.height == 547);
static_assert(resized.crop_height == 762 && resized.crop_y == 165);
// The band is clamped to the image's top edge.
constexpr auto shorter = wm_splash_image_size(1672, 941, 896, 600, 300);
static_assert(shorter.width == 600 && shorter.height == 300);
static_assert(shorter.crop_height == 836 && shorter.crop_y == 105);
// Too short for three quarters of the rows: no artwork rather than a sliver.
static_assert(wm_splash_image_size(1672, 941, 896, 600, 200).height == 0);
static_assert(wm_splash_image_size(200, 600, 896, 600, 375).height == 0);
"""
    subprocess.run(
        [compiler, "-std=c++17", "-fsyntax-only", "-x", "c++", "-",
         "-I", "src/source/blender/windowmanager/intern"],
        input=source, text=True, check=True,
    )


def test_short_splash_narrows_its_menu_with_the_artwork():
    source = Path("src/source/blender/windowmanager/intern/wm_splash_screen.cc").read_text()
    create = source.split("static ui::Block *wm_block_splash_create", 1)[1]
    resolve = create.index("ui::block_layout_resolve")
    assert resolve < create.index("wm_block_splash_image(") < create.index("block_mixar_scale_x(")
    assert create.index("block_mixar_scale_x(") < create.index("splash_width = ibuf->x;")
    assert create.index("splash_width = ibuf->x;") < create.index("wm_splash_draw_artwork(")
    # The artwork is never offset inside a wider splash.
    artwork = source.split("static void wm_splash_draw_artwork", 1)[1].split("\n}\n", 1)[0]
    assert "wm_block_splash_image(" not in artwork


def test_splash_artwork_crops_before_scaling():
    source = Path("src/source/blender/windowmanager/intern/wm_splash_artwork.cc").read_text()
    image = source.split("ImBuf *wm_block_splash_image(", 1)[1].split("\n}\n", 1)[0]
    assert "IMB_crop(ibuf, int2(0, size.crop_y), int2(ibuf->x, size.crop_height))" in image
    assert image.index("IMB_crop(") < image.index("IMB_scale(")
