# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The present's motion curves and stage layout."""

import math

import pytest

from mixar.modules.buildmas import constants as C
from mixar.modules.buildmas.core import anim, layout


def test_idle_pose_is_bounded_and_periodic():
    for i in range(400):
        t = i * 0.017
        pose = anim.idle_pose(t)
        assert abs(pose.rot) <= 3.5 and 0.0 <= pose.dy <= 0.09
        assert 0.9 < pose.sx < 1.1 and 0.9 < pose.sy < 1.1


def test_shake_grows_with_clicks_and_settles():
    peak = [max(abs(anim.shake_pose(i * 0.005, c).rot) for i in range(100))
            for c in range(3)]
    assert peak[0] < peak[1] < peak[2]
    assert anim.shake_pose(1.0, 2) == anim.REST
    assert anim.shake_pose(-0.1, 2) == anim.REST


def test_lid_flies_up_then_fades():
    assert anim.lid_flight(0.0) == (0.0, 0.0, 0.0, 1.0)
    _dx, dy, _rot, alpha = anim.lid_flight(0.3)
    assert dy > 0.5 and alpha == 1.0
    assert anim.lid_flight(1.2)[3] == 0.0


def test_card_rises_after_the_coins_and_lands_by_reveal():
    assert anim.card_rise(0.0) == pytest.approx(0.0, abs=1e-6)
    assert anim.card_rise(C.CARD_RISE_AT_S - 0.01) == pytest.approx(0.0, abs=1e-6)
    assert anim.card_rise(C.BURST_S) == pytest.approx(1.0)
    assert anim.count_up(C.CARD_RISE_AT_S) == 0.0
    assert anim.count_up(C.CARD_RISE_AT_S + 0.2 + C.COUNT_UP_S) == 1.0


def test_box_stays_under_the_card():
    dy, alpha = anim.box_sink(10.0)
    assert -0.4 < dy < 0.0 and alpha > 0.8


def test_snow_stays_in_region():
    flakes = anim.make_snow()
    for t in (0.0, 3.3, 120.0):
        for flake in flakes:
            x, y, r, a = anim.flake_at(flake, t, 800.0, 600.0)
            assert -20.0 <= x <= 820.0 and -20.0 <= y <= 620.0
            assert r > 0.0 and 0.0 < a <= 1.0


@pytest.mark.parametrize("w, h, s", [
    (1600, 900, 1.0), (900, 560, 1.0), (2400, 1300, 2.0), (700, 420, 1.0),
])
def test_stage_fits(w, h, s):
    stage = layout.compute(w, h, s, close_w=80.0 * s)
    box = layout.box_rect(stage)
    assert 0 <= box[0] and box[2] <= w and box[1] >= 0
    # The headline sits above the bow, the teaser below the box.
    assert stage.headline_y > stage.oy + stage.box_size * 0.95
    assert stage.teaser_y < stage.oy
    assert stage.close[2] <= w and stage.close[3] <= h
    x0, y0, x1, y1 = stage.card
    assert x0 >= 0 and x1 <= w and y0 >= 0 and y1 <= h
    buttons = layout.card_buttons(stage.card, s, (120.0, 90.0))
    for rect in buttons.values():
        assert x0 <= rect[0] < rect[2] <= x1 and y0 <= rect[1] < rect[3] <= y1
    assert buttons["secondary"][2] <= buttons["primary"][0]


def test_card_rise_starts_at_box_and_ends_centred():
    stage = layout.compute(1600, 900, 1.0, 80.0)
    start = layout.card_at(stage, 0.0)
    end = layout.card_at(stage, 1.0)
    assert end == pytest.approx(stage.card)
    assert (start[1] + start[3]) * 0.5 == pytest.approx(stage.oy + stage.box_size * 0.6)
    assert (start[2] - start[0]) < (end[2] - end[0])


def test_buttons_shrink_to_a_narrow_card():
    buttons = layout.card_buttons((0.0, 0.0, 260.0, 300.0), 1.0, (300.0, 200.0))
    assert buttons["secondary"][0] >= 24.0 - 1e-6
    assert buttons["primary"][2] <= 236.0 + 1e-6


def test_inside_and_to_window():
    assert layout.inside((0, 0, 10, 10), 5, 5)
    assert not layout.inside((0, 0, 10, 10), 11, 5)
    assert not layout.inside(None, 0, 0)
    assert layout.to_window((1, 2, 3, 4), 10, 20) == (11, 22, 13, 24)
    assert math.isfinite(layout.compute(10, 10, 1.0, 50).box_size)


def test_top_inset_keeps_the_close_button_below_the_header():
    plain = layout.compute(1600, 900, 1.0, 80.0)
    inset = layout.compute(1600, 900, 1.0, 80.0, top_inset=60.0)
    assert inset.close[3] <= 900 - 60.0
    assert inset.eyebrow_y < plain.eyebrow_y
    assert inset.card[3] <= 900 - 60.0
