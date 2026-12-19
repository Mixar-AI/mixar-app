# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Christmas theme: snow over the Agent island, a Santa hat on its status pill.

The season rule is pure Python and tested directly. The native half is pinned
at source level (none of it is reachable from Python): the hat outline must fit
the pill's headroom, snow must stay a composite-only overlay whose frames stop
by themselves, and the window shape must carry the hat on both platforms.
"""

import datetime
import importlib.util
import math
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EDITOR = ROOT / "src" / "source" / "blender" / "editors" / "space_agent_bubble"
GHOST = ROOT / "src" / "intern" / "ghost" / "intern"
SEASONAL = (
    ROOT / "src" / "scripts" / "mixar" / "modules" / "agent_bubble" / "core" / "seasonal_theme.py"
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _fn_body(src: str, signature: str) -> str:
    start = src.index(signature)
    return src[start : src.index("\n}\n", start)]


@pytest.fixture(scope="module")
def seasonal():
    spec = importlib.util.spec_from_file_location("seasonal_theme_under_test", SEASONAL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestSeason:
    @pytest.mark.parametrize("day", ["2026-12-01", "2026-12-16", "2026-12-31", "2027-01-06"])
    def test_on_by_default_through_the_holidays(self, seasonal, day):
        assert seasonal.resolve(None, datetime.date.fromisoformat(day)) is True

    @pytest.mark.parametrize("day", ["2026-11-30", "2027-01-07", "2027-07-04"])
    def test_off_by_default_outside_them(self, seasonal, day):
        assert seasonal.resolve(None, datetime.date.fromisoformat(day)) is False

    def test_a_choice_holds_for_the_rest_of_its_season(self, seasonal):
        off = seasonal.make_choice(False, datetime.date(2026, 12, 16))
        assert seasonal.resolve(off, datetime.date(2026, 12, 24)) is False
        assert seasonal.resolve(off, datetime.date(2027, 1, 2)) is False

    def test_the_next_season_starts_from_the_default_again(self, seasonal):
        off = seasonal.make_choice(False, datetime.date(2026, 12, 16))
        assert seasonal.resolve(off, datetime.date(2027, 12, 2)) is True
        on_in_summer = seasonal.make_choice(True, datetime.date(2026, 6, 1))
        assert seasonal.resolve(on_in_summer, datetime.date(2026, 8, 1)) is False

    @pytest.mark.parametrize("junk", [{}, {"season": 2026}, {"enabled": "yes"}, "on", 1])
    def test_malformed_choices_fall_back_to_the_season(self, seasonal, junk):
        assert seasonal.resolve(junk, datetime.date(2026, 12, 16)) is True
        assert seasonal.resolve(junk, datetime.date(2026, 3, 1)) is False


def _constant(src: str, name: str) -> float:
    match = re.search(rf"\b{name}\s*=\s*([^;]+);", src)
    assert match, name
    expr = match.group(1).replace("float(", "(").replace("f", "")
    return float(eval(expr, {"AGENT_XMAS_PILL_HEADROOM": HEADER["AGENT_XMAS_PILL_HEADROOM"]}))


HEADER_SRC = _read(EDITOR / "agent_ui_christmas.hh")
HEADER = {
    name: int(re.search(rf"\b{name}\s*=\s*(\d+);", HEADER_SRC).group(1))
    for name in (
        "AGENT_XMAS_PILL_W",
        "AGENT_XMAS_PILL_CAPSULE_H",
        "AGENT_XMAS_PILL_HEADROOM",
        "AGENT_XMAS_PILL_SIDE",
        "AGENT_XMAS_HAT_MAX_POINTS",
    )
}


def _hat_polygons(scale=1.0, mirror_w=0.0):
    """The hat outline exactly as agent_ui_christmas_hat_polygons builds it."""
    src = _read(EDITOR / "agent_ui_christmas_hat.cc")
    tilt = _constant(src, "HAT_TILT")
    cx = _constant(src, "HAT_CX")
    cy = _constant(src, "HAT_CY")
    edge = int(_constant(src, "BODY_EDGE_SAMPLES"))
    cap = int(_constant(src, "BRIM_CAP_SAMPLES"))
    pom = int(_constant(src, "POM_SAMPLES"))

    def place(u, v):
        c, s = math.cos(tilt), math.sin(tilt)
        u = -u  # tip flipped, tilt kept
        x = (cx + u * c - v * s) * scale
        return (mirror_w - x if mirror_w > 0 else x, (cy - (u * s + v * c)) * scale)

    def bez(a, b, c, t):
        k = 1 - t
        return k * k * a + 2 * k * t * b + t * t * c

    body = [place(bez(10, 5.5, 11, i / (edge - 1)), bez(1.5, 6, 9, i / (edge - 1)))
            for i in range(edge)]
    body += [place(bez(11, -7, -10, i / (edge - 1)), bez(9, 12, 1.5, i / (edge - 1)))
             for i in range(1, edge)]
    brim = []
    for side in range(2):
        cu = 8.9 if side == 0 else -8.9
        a0 = -math.pi / 2 if side == 0 else math.pi / 2
        for i in range(cap):
            a = a0 + math.pi * i / (cap - 1)
            brim.append(place(cu + 2.6 * math.cos(a), 2.6 * math.sin(a)))
    pompom = [place(11.6 + 3.1 * math.cos(2 * math.pi * i / pom),
                    8.6 + 3.1 * math.sin(2 * math.pi * i / pom)) for i in range(pom)]
    return [body, brim, pompom]


class TestHatGeometry:
    def test_the_python_mirror_matches_the_source(self):
        src = _read(EDITOR / "agent_ui_christmas_hat.cc")
        for literal in ("bezier(10.0f, 5.5f, 11.0f, t), bezier(1.5f, 6.0f, 9.0f, t)",
                        "bezier(11.0f, -7.0f, -10.0f, t), bezier(9.0f, 12.0f, 1.5f, t)",
                        "brim_half = 11.5f", "brim_r = 2.6f",
                        "place(seat, 11.6f + 3.1f * std::cos(a), 8.6f + 3.1f * std::sin(a)"):
            assert literal in src, literal

    def test_the_hat_fits_the_pill_window(self):
        side = HEADER["AGENT_XMAS_PILL_SIDE"]
        width = HEADER["AGENT_XMAS_PILL_W"] + side
        height = HEADER["AGENT_XMAS_PILL_CAPSULE_H"] + HEADER["AGENT_XMAS_PILL_HEADROOM"]
        points = [p for poly in _hat_polygons() for p in poly]
        assert len(points) <= HEADER["AGENT_XMAS_HAT_MAX_POINTS"]
        for x, y in points:
            # One pixel of the anti-aliased feather must also stay inside.
            assert 1.0 <= x <= width - 1.0, (x, y)
            assert 1.0 <= y <= height - 1.0, (x, y)
        # It hangs off the capsule's corner, into the side margin.
        assert min(x for x, _y in points) < side - 4.0

    def test_the_hat_sits_on_the_capsule(self):
        """Its brim reaches the capsule: a floating hat is not being worn."""
        headroom = HEADER["AGENT_XMAS_PILL_HEADROOM"]
        brim = _hat_polygons()[1]
        assert max(y for _x, y in brim) > headroom + 2.0
        assert min(y for _x, y in _hat_polygons()[0]) < headroom - 5.0  # tilted over the corner

    def test_every_piece_is_star_shaped_about_its_centroid(self):
        """The painter fans each piece from its centroid; a piece that is not
        star-shaped about it would fold triangles over each other."""
        for poly in _hat_polygons():
            cx = sum(x for x, _ in poly) / len(poly)
            cy = sum(y for _, y in poly) / len(poly)
            angles = [math.atan2(y - cy, x - cx) for x, y in poly]
            turn = 0.0
            for a, b in zip(angles, angles[1:] + angles[:1]):
                d = (b - a + math.pi) % (2 * math.pi) - math.pi
                assert d != 0.0
                turn += d
                assert math.copysign(1.0, d) == math.copysign(1.0, turn), "fan folds back"
            assert abs(abs(turn) - 2 * math.pi) < 1e-6


@pytest.fixture(scope="module")
def space():
    return _read(EDITOR / "space_agent_bubble.cc")


@pytest.fixture(scope="module")
def snow():
    return _read(EDITOR / "agent_ui_christmas_snow.cc")


class TestSnowIsACompositeOnlyOverlay:
    def test_every_island_region_paints_snow_in_its_overlay(self, space):
        overlays = re.findall(r"art->draw_overlay = (\w+);", space)
        assert overlays.count("agent_bubble_island_region_draw_overlay") == 3
        assert "agent_bubble_header_region_draw_overlay" in overlays
        header = _fn_body(space, "static void agent_bubble_header_region_draw_overlay(")
        assert "agent_ui_christmas_snow_draw(C, region);" in header

    def test_the_regular_draws_never_paint_snow(self, space):
        """A snow frame must not re-render the transcript or the composer."""
        for signature in ("static void agent_bubble_island_region_draw(",
                          "static void agent_bubble_composer_region_draw(",
                          "void agent_bubble_header_region_draw("):
            # The pill's header draw only ARMS the timer for its own flakes.
            assert "christmas_snow_draw" not in _fn_body(space, signature), signature

    def test_frames_are_composite_only_and_one_shot(self, snow):
        tick = _fn_body(snow, "double tick(")
        assert "WM_paint_cursor_tag_redraw(" in tick
        assert "ED_region_tag_redraw" not in snow
        assert "return -1.0;" in tick
        assert "agent_ui_christmas_enabled(" in tick
        assert "Mixar_WindowCanAnimate(" in tick

    def test_snow_is_premultiplied_and_batched(self, snow):
        paint = _fn_body(snow, "void paint_flakes(")
        assert "GPU_BLEND_ALPHA_PREMULT" in paint
        assert paint.count("immBegin(") == 1, "one draw call for every flake"
        assert snow.count("immBegin(") == 1
        for fn in ("void agent_ui_christmas_snow_draw(", "void agent_ui_christmas_pill_snow("):
            assert "paint_flakes(" in _fn_body(snow, fn), fn

    def test_teardown_forgets_the_timer(self, space):
        assert "agent_ui_christmas_snow_forget();" in _fn_body(
            space, "void ED_agent_bubble_windows_closed()")
        assert "agent_ui_christmas_snow_forget(ghostwin);" in _fn_body(
            space, "void ED_agent_bubble_window_freed(")


class TestThePillWearsTheHat:
    def test_every_compact_size_includes_the_headroom(self, space):
        compact = re.findall(r"pill_compact_height\(", space)
        # creation rect, region, force size; restore; tick; screen-top reserve
        assert len(compact) >= 6
        assert "pill_rect.ymax = AGENT_BUBBLE_PILL_HEIGHT;" not in space

    def test_the_shape_follows_every_compact_size(self, space):
        assert space.count("pill_compact_shape_apply(") >= 4
        tick = _fn_body(space, "static wmOperatorStatus mixar_bubble_hover_tick_exec(")
        assert "agent_ui_christmas_enabled(" in tick
        assert "pill_compact_shape_apply(g_pill_ghostwin, hat);" in tick
        assert "Mixar_WindowPositionAboveParent(g_pill_ghostwin," in tick

    def test_the_painter_reads_the_window_not_the_switch(self):
        draw = _fn_body(_read(EDITOR / "agent_ui_draw.cc"), "void agent_ui_draw_status_pill(")
        assert "agent_ui_christmas_pill_hat(width, height, &capsule)" in draw
        assert "agent_ui_christmas_enabled" not in draw
        # Compact branch and elongated (resting) branch each wear it.
        assert draw.count("agent_ui_christmas_draw_hat(width, height);") == 2
        # The compact capsule is drawn inside its left margin.
        assert "pill.xmin = x0;" in draw
        assert draw.count("agent_ui_christmas_pill_snow(w, h);") == 1

    def test_win32_shape_is_capsule_plus_ornament(self):
        src = _read(GHOST / "GHOST_SystemWin32.cc")
        region = _fn_body(src, "static void mixar_window_apply_corner_region(")
        assert "CombineRgn(rgn, rgn, piece, RGN_OR)" in region
        assert "CreateRoundRectRgn(left, top, w - right + 1," in region
        plain = _fn_body(src, 'extern "C" void Mixar_WindowSetCornerRadius(')
        assert "ornament_counts.clear();" in plain, "a plain radius must take the hat off"

    def test_cocoa_shape_survives_the_glass_swap(self):
        glass = _read(GHOST / "GHOST_MixarGlassCocoa.mm")
        enable = _fn_body(glass, "bool Mixar_CocoaGlassSetEnabled(")
        assert "Mixar_CocoaOrnamentApply(win);" in enable
        system = _read(GHOST / "GHOST_SystemCocoa.mm")
        plain = _fn_body(system, 'extern "C" void Mixar_WindowSetCornerRadius(')
        assert "Mixar_CocoaOrnamentSet(win, 0.0f, 0.0f, 0.0f, 0.0f, nullptr, nullptr, 0);" in plain
        assert 'extern "C" void Mixar_WindowSetCapsuleOrnament(' in system


REST_SIZES = {  # (capsule width, capsule height) for the resting pill and its Sketch size
    "large": (304, 44),
    "sketch": (352, 52),
}


def _rest_headroom(capsule_h):
    src = _read(EDITOR / "agent_ui_christmas.hh")
    num, den = re.search(
        r"AGENT_XMAS_REST_HEADROOM_RATIO = ([\d.]+)f / ([\d.]+)f;", src).groups()
    return round(capsule_h * float(num) / float(den))


def _rest_side(capsule_h):
    return round(_rest_headroom(capsule_h) * HEADER["AGENT_XMAS_PILL_SIDE"]
                 / HEADER["AGENT_XMAS_PILL_HEADROOM"])


class TestTheRestingPillWearsTheHat:
    @pytest.mark.parametrize("size", sorted(REST_SIZES))
    def test_the_mirrored_hat_fits_the_top_right(self, size):
        capsule_w, capsule = REST_SIZES[size]
        headroom = _rest_headroom(capsule)
        width = capsule_w + _rest_side(capsule)
        height = capsule + headroom
        scale = headroom / HEADER["AGENT_XMAS_PILL_HEADROOM"]
        polygons = _hat_polygons(scale, width)
        for x, y in (p for poly in polygons for p in poly):
            assert 1.0 <= y <= height - 1.0, (x, y)
            assert width * 0.75 <= x <= width - 1.0, (x, y)
        # It hangs off the capsule's top-right corner, into the side margin.
        assert max(x for poly in polygons for x, _y in poly) > capsule_w + 4.0
        # The brim reaches the capsule.
        assert max(y for _x, y in polygons[1]) > headroom + 2.0

    def test_the_painter_tells_the_shapes_apart(self):
        """Elongated hat windows stay over 4:1 and under the hat cut-off;
        plain resting pills stay over it; the compact hat window is not
        elongated."""
        src = _read(EDITOR / "agent_ui_christmas_hat.cc")
        cut = _constant(src, "REST_HAT_MAX_ASPECT")
        for width, capsule in REST_SIZES.values():
            with_hat = (width + _rest_side(capsule)) / (capsule + _rest_headroom(capsule))
            assert 4.0 < with_hat < cut - 0.5
            assert width / capsule > cut + 0.5
        compact = (HEADER["AGENT_XMAS_PILL_W"] + HEADER["AGENT_XMAS_PILL_SIDE"]) / (
            HEADER["AGENT_XMAS_PILL_CAPSULE_H"] + HEADER["AGENT_XMAS_PILL_HEADROOM"])
        assert compact < 4.0

    def test_every_resting_size_takes_the_shape(self, space):
        sizes = space.count(
            "pill_set_size(C, pill_rest_window_width(), pill_rest_height(), pill_rest_radius());")
        applies = space.count("pill_rest_shape_apply(g_pill_ghostwin);")
        # pill_set_size sites plus the two minimise-finish branches.
        assert sizes >= 3 and applies >= sizes + 2
        assert "Mixar_WindowSetCornerRadius(g_pill_ghostwin, pill_rest_radius());" not in space
        tick = _fn_body(space, "static wmOperatorStatus mixar_bubble_hover_tick_exec(")
        assert "pill_rest_mode_refresh(CTX_wm_manager(C))" in tick

    def test_the_hat_does_not_move_the_capsule_seat(self, space):
        """The window grows upward: seats are bottom-anchored via the full
        height, and the Cinema band is the capsule only."""
        band = _fn_body(space, "int ED_agent_bubble_pill_band_px(")
        assert "pill_rest_capsule_height()" in band
        assert "return AGENT_BUBBLE_PILL_HEIGHT_LARGE - pill_rest_height();" in space

    def test_resting_snow_is_armed_by_the_pill_paint(self, space, snow):
        header = _fn_body(space, "void agent_bubble_header_region_draw(")
        assert "agent_ui_christmas_snow_arm(C, win);" in header
        arm = _fn_body(snow, "void agent_ui_christmas_snow_arm(")
        assert "agent_ui_christmas_enabled(" in arm


def test_the_tips_flop_outward():
    """The compact hat's pom-pom hangs toward its left corner, the resting
    hat's toward its right."""
    width, capsule = REST_SIZES["large"]
    compact = _hat_polygons()
    body_cx = sum(x for x, _ in compact[0]) / len(compact[0])
    assert sum(x for x, _ in compact[2]) / len(compact[2]) < body_cx
    headroom = _rest_headroom(capsule)
    rest = _hat_polygons(headroom / HEADER["AGENT_XMAS_PILL_HEADROOM"], width + _rest_side(capsule))
    body_cx = sum(x for x, _ in rest[0]) / len(rest[0])
    assert sum(x for x, _ in rest[2]) / len(rest[2]) > body_cx
