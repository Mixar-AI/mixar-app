# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the `MIXAR-2197` hunk in
`src/source/blender/windowmanager/intern/wm_event_system.cc` (mixar-backend#2197).

`wm_paintcursor_test` runs on every mouse move and modifier key. It polled the
paint cursors with `screen->active_region` as the context region but left the
context area as the area under the cursor. A modifier key pressed with the
cursor outside every area (past the window edge, or during a window resize)
left that area null beside a stale active region, and the 3D cursor-snap poll
(registered by the Measure and Add Primitive tools) read
`CTX_wm_area(C)->spacetype` and crashed. The poll now runs with the area that
owns the region, found among the window's areas including the global ones, and
is skipped when no area of the window owns it.

Delete the hunk once upstream sets the area there too.
The harness case `AP-2197` replays the crash in the app."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "src" / "source/blender/windowmanager/intern/wm_event_system.cc"
MARKED = re.compile(r"/\* MIXAR-2197 begin:.*?/\* MIXAR-2197 end \*/", re.S)


def _function(text: str, name: str) -> str:
    start = text.index(f" {name}(")
    start = text.rindex("\n", 0, start) + 1
    return text[start:text.index("\n}\n", start) + 3]


def _strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def _ordered(text: str, *parts: str) -> bool:
    cursor = 0
    for part in parts:
        found = text.find(part, cursor)
        if found == -1:
            return False
        cursor = found + len(part)
    return True


def test_active_region_poll_runs_with_its_owning_area():
    body = _function(OVERLAY.read_text(encoding="utf-8"), "wm_paintcursor_test")
    hunks = MARKED.findall(body)
    assert len(hunks) == 1, "expected exactly one MIXAR-2197 hunk in wm_paintcursor_test"
    hunk = _strip_comments(hunks[0])
    assert _ordered(
        hunk,
        "ScrArea *region_area = nullptr;",
        "ED_screen_areas_iter (CTX_wm_window(C), screen, area_iter)",
        "BLI_findindex(&area_iter->regionbase, region) != -1",
        "region_area = area_iter;",
        "if (region_area) {",
        "ScrArea *prev_area = CTX_wm_area(C);",
        "ARegion *prev_region = CTX_wm_region(C);",
        # Area first: CTX_wm_area_set clears the context region.
        "CTX_wm_area_set(C, region_area);",
        "CTX_wm_region_set(C, region);",
        "wm_paintcursor_tag(C, wm, region);",
        "CTX_wm_area_set(C, prev_area);",
        "CTX_wm_region_set(C, prev_region);",
    )


def test_no_unguarded_region_only_context_before_the_poll():
    """The old path set only the region and polled; it must not come back."""
    body = _strip_comments(
        _function(OVERLAY.read_text(encoding="utf-8"), "wm_paintcursor_test")
    )
    first_block = body[: body.index("BLI_rcti_isect_pt_v(&region->winrct, event->prev_xy)")]
    assert first_block.count("wm_paintcursor_tag(") == 1
    assert first_block.index("CTX_wm_area_set(C, region_area);") < first_block.index(
        "wm_paintcursor_tag("
    )
