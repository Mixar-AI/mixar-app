# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the top bar's one height source (Mixar-AI/mixar-texture-painting#2237).

Two code paths lay out a window's global areas. `screen_global_topbar_area_refresh`
(`editors/screen/screen_edit.cc`) writes the top bar's vertices and its DPI-independent
`cur_fixed_height`; `screen_geom_vertices_scale` (`screen_geometry.cc`, stock) then moves
them to `ED_area_global_size_y` (`area.cc`). A full screen refresh runs both, but
`wm_window_ghostwindow_ensure` ends with the first alone, for every window, whenever any
window opens (`WM_check`). Mixar used to size the bar at 40 px in the second path only,
so opening the Agent island or pill left the main window's top-bar vertices header-sized
(27 px) under regions laid out at 41 px; the next width change of the right header
(signing in) re-laid the bar out from those vertices and collapsed it.

Now the first path is the only place the height is set: it stores
`mixar_chrome::topbar_height` and writes the final scaled span, so the second path finds
nothing to change. `ED_area_global_size_y` is upstream's again. The overlay is upstream's
`screen_edit.cc` plus the hunks fenced by `/* MIXAR-2237 begin */ ... /* MIXAR-2237 end */`.
Replayed in the app by the QA harness regression case for #2237."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCREEN = "source/blender/editors/screen"
OVERLAY = ROOT / "src" / SCREEN / "screen_edit.cc"
AREA = ROOT / "src" / SCREEN / "area.cc"
# A linked worktree (`<checkout>/.worktrees/<name>`) has no submodule checkout of its own;
# read the main checkout's, as `settings.sh` does.
UPSTREAM_ROOTS = (ROOT / "upstream", ROOT.parents[1] / "upstream")
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2237 begin \*/\n.*?[ \t]*/\* MIXAR-2237 end \*/\n", re.S)
# What each fenced hunk replaces, in file order.
UPSTREAM_HUNKS = (
    "",
    "  const short size = screen_global_header_size();\n"
    "  rcti rect;\n"
    "\n"
    "  /* Use content rect to account for CSD, converted to inclusive bounds for area geometry. */\n"
    "  WM_window_rect_calc(win, &rect);\n"
    "  rect.xmax -= 1;\n"
    "  rect.ymin = (rect.ymax - 1) - size;\n"
    "  rect.ymax -= 1;\n",
)


def _upstream(name: str) -> str:
    path = next((r / SCREEN / name for r in UPSTREAM_ROOTS if (r / SCREEN / name).exists()), None)
    if path is None:
        pytest.skip("upstream submodule not checked out")
    return path.read_text(encoding="utf-8")


def _code(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def _function(text: str, signature: str) -> str:
    start = text.index(signature)
    return text[start:text.index("\n}\n", start) + 3]


def _hunks(text: str) -> list[str]:
    return MARKED.findall(text)


def test_the_overlay_is_upstream_plus_the_marked_hunks():
    """Keep the change fenced so an upstream bump is a re-copy plus re-apply."""
    up = _upstream("screen_edit.cc")
    ov = OVERLAY.read_text(encoding="utf-8")
    assert MIXAR_SPDX in ov
    assert len(_hunks(ov)) == len(UPSTREAM_HUNKS)
    replacements = iter(UPSTREAM_HUNKS)
    unpatched = MARKED.sub(lambda _m: next(replacements), ov.replace(MIXAR_SPDX, "", 1))
    if UPSTREAM_HUNKS[1] not in _function(up, "static void screen_global_topbar_area_refresh("):
        pytest.fail(
            "upstream changed screen_global_topbar_area_refresh: re-copy screen_edit.cc and "
            "re-apply the MIXAR-2237 hunks so the top bar still gets Mixar's height and span"
        )
    if unpatched != up:
        old, new = unpatched.splitlines(), up.splitlines()
        line = next((i for i, p in enumerate(zip(old, new)) if p[0] != p[1]), min(len(old), len(new)))
        pytest.fail(
            "upstream screen_edit.cc changed (first difference at upstream line "
            f"{line + 1}), or an overlay edit is not fenced: re-copy the upstream file and "
            "re-apply the MIXAR-2237 hunks",
            pytrace=False,
        )


def test_the_topbar_refresh_sets_mixars_height_and_final_span():
    ov = OVERLAY.read_text(encoding="utf-8")
    body = _code(_function(ov, "static void screen_global_topbar_area_refresh("))
    assert "const short size = short(ui::mixar_chrome::topbar_height);" in body
    assert "const int span = round_fl_to_int(size * UI_SCALE_FAC) - 1 + int(U.pixelsize);" in body
    assert "rect.ymin = (rect.ymax - 1) - span;" in body
    assert "screen_global_header_size" not in body
    # The stored height (and the min/max of a new area) is the DPI-independent size.
    assert "GLOBAL_AREA_ALIGN_TOP, &rect, size, size, size);" in body
    # The status bar keeps upstream's header-derived size.
    status = _code(_function(ov, "static void screen_global_statusbar_area_refresh("))
    assert "0.85f * screen_global_header_size()" in status


def test_the_span_is_the_one_vertices_scale_gives_a_top_aligned_global_area():
    """If upstream changes how it places global areas, re-derive the hunk's span."""
    geometry = _code(_function(_upstream("screen_geometry.cc"),
                               "void screen_geom_vertices_scale(const wmWindow *win"))
    loop = geometry[geometry.index("for (ScrArea &area : win->global_areas.areabase)"):]
    assert "int height = ED_area_global_size_y(&area) - 1;" in loop
    assert loop.count("height += U.pixelsize;") == 2
    assert "if (area.v1->vec.y > window_rect.ymin) {\n      height += U.pixelsize;" in loop
    assert "if (area.v2->vec.y < (window_rect.ymax - 1)) {\n      height += U.pixelsize;" in loop
    assert "area.v2->vec.y = area.v3->vec.y = window_rect.ymax - 1;" in loop
    assert "area.v1->vec.y = area.v4->vec.y = area.v2->vec.y - height;" in loop
    assert not (ROOT / "src" / SCREEN / "screen_geometry.cc").exists()


def test_global_size_reads_the_stored_height_only():
    """No second top-bar height: the area height comes from `cur_fixed_height`."""
    area = AREA.read_text(encoding="utf-8")
    body = _function(area, "int ED_area_global_size_y(const ScrArea *area)")
    assert body == _function(_upstream("area.cc"), "int ED_area_global_size_y(const ScrArea *area)")
    for name in ("ED_area_global_min_size_y", "ED_area_global_max_size_y"):
        pinned = _code(_function(area, f"int {name}(const ScrArea *area)"))
        assert "if (area->spacetype == SPACE_TOPBAR) {\n    return ED_area_global_size_y(area);" in pinned
    assert "topbar_height" not in _code(area).split("int ED_area_headersize()", 1)[1]
