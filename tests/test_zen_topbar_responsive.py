# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Width-driven layout of the Zen menu bar and scene toolbar."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mixar.modules.common.utils import topbar_layout as bar
from mixar.modules.director.ui.headers import director_header
from mixar.modules.space_mixie_chat.constants import SOUND_FEEDBACK_WIDTHS
from mixar.modules.workflow.core import zen_toolbar_layout as tiers
from mixar.modules.workflow.ui.headers import mode_filter_header as header


# -- Scene toolbar tiers ----------------------------------------------------

def test_tiers_follow_lane_budgets_not_fixed_breakpoints():
    # Animation browsing lives in the floating object menu, freeing room
    # for inline render settings at 1512 logical pixels.
    assert tiers.tier_for_width(1512) == tiers.FULL
    assert tiers.tier_for_width(tiers.required_width(tiers.FULL) - 1) == tiers.COMPACT


def test_each_tier_is_the_widest_that_fits():
    order = [tiers.FULL, tiers.COMPACT, tiers.NARROW, tiers.TIGHT]
    needs = [tiers.required_width(t) for t in order]
    assert needs == sorted(needs, reverse=True)
    for tier, need in zip(order, needs):
        assert tiers.tier_for_width(need) == tier
    assert tiers.tier_for_width(needs[-1] - 1) == tiers.MINIMAL
    assert tiers.tier_for_width(0) == tiers.MINIMAL


def test_every_tier_has_room_for_feedback():
    # The button sits in the left lane; uncounted, it pushed Export off the header.
    lanes = (tiers.LEFT_BASE_PX + tiers.RENDER_PX[tiers.FULL] + tiers.CENTER_PX
             + tiers.RIGHT_FULL_PX + 2 * tiers.MIN_GAP_PX)
    assert tiers.required_width(tiers.FULL) == lanes + tiers.FEEDBACK_ICON_PX


def test_feedback_shows_its_label_only_where_it_fits():
    label = tiers.FEEDBACK_PX - tiers.FEEDBACK_ICON_PX
    for tier in (tiers.FULL, tiers.COMPACT):
        need = tiers.required_width(tier)
        assert not tiers.feedback_label_fits(need + label - 1)
        assert tiers.feedback_label_fits(need + label)
    assert not tiers.feedback_label_fits(tiers.required_width(tiers.COMPACT) - 1)
    need = tiers.required_width(tiers.FULL, object_controls=True) + label
    assert tiers.feedback_label_fits(need, object_controls=True)
    assert not tiers.feedback_label_fits(need - 1, object_controls=True)


@pytest.mark.parametrize("ui_scale,pixel_size,unit", [
    (1.0, 1.0, 20), (2.0, 2.0, 40), (1.25, 1.0, 25), (0.8, 1.0, 16), (0.8056, 1.0, 17)])
def test_header_width_is_counted_in_the_apps_rounded_units(ui_scale, pixel_size, unit):
    assert tiers.logical_width(unit * 75, ui_scale, pixel_size) == pytest.approx(1500)


def test_overflow_keeps_every_control_reachable():
    assert tiers.overflow_sections(tiers.FULL) == ()
    assert tiers.overflow_sections(tiers.COMPACT) == ()
    assert tiers.overflow_sections(tiers.NARROW) == ("PLAYBACK", "SKY", "EXPORT")
    assert tiers.overflow_sections(tiers.TIGHT)[0] == "CINEMA"
    assert set(tiers.overflow_sections(tiers.MINIMAL)) == {
        "CINEMA", "GUIDES", "PLAYBACK", "SKY", "EXPORT"}


# -- Menu bar lanes ---------------------------------------------------------

def test_menus_collapse_only_when_they_reach_the_slider():
    assert not bar.collapse_editor_menus(1512)
    assert not bar.collapse_editor_menus(800)
    assert bar.collapse_editor_menus(700)
    # Engine's Workspaces icon follows the menus, so it collapses sooner.
    width = 2 * (bar.EDITOR_MENUS_PX + bar.SLIDER_HALF_UNITS * bar.UNIT_PX
                 + bar.SLIDER_CLEARANCE_PX) + 10
    assert not bar.collapse_editor_menus(width)
    assert bar.collapse_editor_menus(width, engine=True)


@pytest.mark.parametrize("width", [3000, 1512, 1024, 900, 800, 700, 600, 400])
@pytest.mark.parametrize("engine", [False, True])
@pytest.mark.parametrize("email", ["rahul@mixar.app",
                                   "someone.with.a.very.long.name@example-company.com"])
def test_profile_pill_stays_inside_its_lane(width, engine, email):
    units, label = bar.profile_pill(email, width, engine=engine)
    lane = bar.side_lane_px(width) - bar.RIGHT_FIXED_PX
    if engine:
        lane -= bar.ENGINE_RIGHT_EXTRA_PX
    if label:
        assert units * bar.UNIT_PX <= lane
        assert len(label) <= len(email)
        if label != email:
            assert bar.ELLIPSIS in label and label.endswith(email[-3:])
    else:
        assert units == bar.PROFILE_AVATAR_UNITS


def test_profile_pill_keeps_full_email_when_it_fits():
    email = "rahul@mixar.app"
    assert bar.profile_pill(email, 1512) == (len(email) * 0.35 + 3.8, email)


def test_truncate_middle():
    assert bar.truncate_middle("abcdef", 10) == "abcdef"
    assert bar.truncate_middle("abcdefghij", 5) == "ab…ij"
    assert bar.truncate_middle("abc", 1) == "…"
    assert bar.truncate_middle("abc", 0) == ""


@pytest.mark.parametrize("width,collapsed", [(1512, False), (600, True)])
def test_zen_header_collapses_menus_on_narrow_windows(monkeypatch, width, collapsed):
    editor_menus = MagicMock()
    types = SimpleNamespace(TOPBAR_MT_editor_menus=editor_menus,
                            MIXAR_MT_editor_menus_collapsed=object())
    monkeypatch.setattr(header, "bpy", SimpleNamespace(types=types))
    monkeypatch.setattr(header, "_draw_mode_slider", MagicMock())
    layout = MagicMock()
    context = SimpleNamespace(
        window=object(), screen=SimpleNamespace(show_fullscreen=False),
        workspace=SimpleNamespace(name="Zen Mode"),
        area=SimpleNamespace(width=width * 2),
        preferences=SimpleNamespace(system=SimpleNamespace(ui_scale=2.0)),
    )

    header._patched_draw_left(SimpleNamespace(layout=layout), context)

    if collapsed:
        layout.menu.assert_called_once_with(
            "MIXAR_MT_editor_menus_collapsed", text="", icon="MIXAR_ICON")
        editor_menus.draw_collapsible.assert_not_called()
    else:
        editor_menus.draw_collapsible.assert_called_once_with(context, layout)
        layout.menu.assert_not_called()


def test_object_controls_button_counts_against_the_left_lane():
    for tier in (tiers.FULL, tiers.COMPACT, tiers.NARROW, tiers.TIGHT):
        assert (tiers.required_width(tier, object_controls=True)
                > tiers.required_width(tier))
    width = tiers.required_width(tiers.FULL)
    assert tiers.tier_for_width(width) == tiers.FULL
    assert tiers.tier_for_width(width, object_controls=True) == tiers.COMPACT


@pytest.mark.parametrize("engine", [False, True])
def test_login_turns_icon_only_before_reaching_the_slider(engine):
    assert bar.login_button(1512) == (bar.LOGIN_UNITS, "Login")
    for width in (3000, 1512, 1024, 900, 760, 640, 560, 400):
        units, label = bar.login_button(width, engine=engine)
        lane = bar.side_lane_px(width) - bar.RIGHT_FIXED_PX
        if engine:
            lane -= bar.ENGINE_RIGHT_EXTRA_PX
        if label:
            assert units * bar.UNIT_PX <= lane
        else:
            assert units == bar.LOGIN_ICON_UNITS
    assert bar.login_button(560, engine=engine)[1] == ""


@pytest.mark.parametrize("logged_in", [False, True])
def test_sound_toggle_gives_way_only_when_the_account_cannot_fit(logged_in):
    assert bar.show_sound_toggle(1512, logged_in=logged_in)
    assert bar.show_sound_toggle(560, logged_in=logged_in)
    # 560 px at 125% UI scale.
    assert not bar.show_sound_toggle(448, logged_in=logged_in)
    units, _ = (bar.profile_pill("a@b.co", 448, sound=False) if logged_in
                else bar.login_button(448, sound=False))
    lane = bar.side_lane_px(448) - bar.RIGHT_FIXED_PX + bar.SOUND_TOGGLE_PX
    assert units * bar.UNIT_PX <= lane


def test_engine_keeps_full_selectors_only_beside_a_whole_account_label():
    short = bar.full_account_units(True, "rahul@mixar.app")
    long = bar.full_account_units(True, "someone.with.a.long.name@example-company.com")
    assert not bar.engine_full_selectors(1600, short)
    assert bar.engine_full_selectors(2400, long)
    assert not bar.engine_full_selectors(1800, long)
    for width in (1640, 1800, 2000, 2400):
        for units in (short, long, bar.LOGIN_UNITS):
            if bar.engine_full_selectors(width, units):
                email = "x" * int(round((units - bar.PROFILE_BASE_UNITS) / bar.PROFILE_CHAR_UNITS))
                assert bar.profile_pill(email, width, engine=True, selectors=True)[1] == email


@pytest.mark.parametrize("scale,compact", [(1.0, False), (1.5, False), (2.0, True)])
@pytest.mark.parametrize("directing", [False, True])
def test_engine_cinema_button_keeps_its_action_at_high_dpi(scale, compact, directing):
    layout = MagicMock()
    context = SimpleNamespace(
        area=SimpleNamespace(width=1280), region=SimpleNamespace(alignment="RIGHT"),
        workspace=SimpleNamespace(name="Layout"),
        preferences=SimpleNamespace(system=SimpleNamespace(ui_scale=scale)),
        scene=SimpleNamespace(mixar_director=SimpleNamespace(is_directing=directing)),
    )
    director_header.draw_director_entry(SimpleNamespace(layout=layout), context)
    op = "mixar.director_finish" if directing else "mixar.director_enter"
    if compact:
        layout.operator.assert_called_once_with(op, text="", icon="CINEMA_REEL", depress=directing)
        layout.row.assert_not_called()
    else:
        row = layout.row.return_value
        row.operator.assert_called_once_with(op, text="Cinema Mode", icon="CINEMA_REEL")
        row.mixar_topbar_element.assert_called_once_with(kind="CINEMA_PILL", active=directing)


@pytest.mark.parametrize("engine,width,fits", [
    (False, 650, False), (False, 1024, True),
    (True, 1024, False), (True, 1512, True),
    (True, 1800, False), (True, 2000, True),
])
def test_sound_confirmation_only_expands_with_room_for_the_entire_hold(engine, width, fits):
    guest = bar.full_account_units(False, "")
    selectors = engine and bar.engine_full_selectors(width, guest)
    assert bar.show_sound_toggle(width, engine=engine)
    units, _ = bar.profile_pill("Guest", width, engine=engine, selectors=selectors)
    assert bar.sound_feedback_fits(
        width, units, SOUND_FEEDBACK_WIDTHS, engine=engine, selectors=selectors) is fits
