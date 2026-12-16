# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The rendered present: frame timeline, placement, confetti and decoding."""

import ast
import time
from pathlib import Path

import numpy as np
import pytest

from mixar.modules.buildmas import constants as C
from mixar.modules.buildmas.core import anim, confetti, sprite

SPRITE_SRC = Path(sprite.__file__)


def test_wrapped_present_drops_in_once_then_loops():
    assert anim.wrapped_frame(0.0) == C.GIFT_INTRO[0]
    intro = C.GIFT_INTRO[1] - C.GIFT_INTRO[0] + 1
    assert anim.wrapped_frame((intro - 0.5) / C.GIFT_FPS) == C.GIFT_INTRO[1]
    seen = {anim.wrapped_frame(i / C.GIFT_FPS) for i in range(intro, intro + 400)}
    assert seen == set(range(C.GIFT_LOOP[0], C.GIFT_LOOP[1] + 1))


def test_opening_plays_once_and_holds_the_pile():
    assert anim.open_frame(0.0) == C.GIFT_OPEN[0]
    assert anim.open_frame(60.0) == C.GIFT_OPEN[1]
    frames = [anim.open_frame(i / C.GIFT_FPS) for i in range(200)]
    assert frames == sorted(frames)


def test_upcoming_follows_the_loop_and_stops_at_the_end():
    assert anim.upcoming(C.GIFT_LOOP[1], 2, False) == \
        [C.GIFT_LOOP[1], C.GIFT_LOOP[0], C.GIFT_LOOP[0] + 1]
    assert anim.upcoming(C.GIFT_OPEN[1] - 1, 5, True) == [C.GIFT_OPEN[1] - 1, C.GIFT_OPEN[1]]


def test_sprite_quad_puts_the_box_on_its_origin():
    size = (448, 431)
    quad = anim.sprite_quad(500.0, 200.0, 221.0, size, anim.REST)
    (x0, y0), (x1, _), (_, y1), _ = quad
    assert x0 == pytest.approx(500.0 - C.GIFT_ANCHOR[0])
    assert y0 == pytest.approx(200.0 - C.GIFT_ANCHOR[1])
    assert (x1 - x0, y1 - y0) == pytest.approx(size)
    # Rotation pivots about the box's bottom centre.
    turned = anim.sprite_quad(0.0, 0.0, 221.0, size, anim.REST._replace(rot=90.0))
    assert turned[0] == pytest.approx((C.GIFT_ANCHOR[1], -C.GIFT_ANCHOR[0]))


def test_confetti_is_plentiful_deterministic_and_clears():
    a, b = confetti.make_field(), confetti.make_field()
    assert np.array_equal(a.a, b.a) and np.array_equal(a.color, b.color)
    total = C.CONFETTI_PIECES + 2 * C.CONFETTI_CANNON_PIECES + C.CONFETTI_RAIN_PIECES
    assert len(a.src) == total >= 500
    before = confetti.triangles(a, 0.0, (400.0, 300.0), 200.0, 800.0, 600.0, 1.0)[0]
    assert len(before) == 0
    pos, col = confetti.triangles(a, 0.9, (400.0, 300.0), 200.0, 800.0, 600.0, 1.0)
    assert len(pos) == len(col) and len(pos) % 6 == 0 and len(pos) // 6 > 300
    assert pos.dtype == np.float32 and col.shape[1] == 4
    assert np.all((col[:, 3] >= 0.0) & (col[:, 3] <= 1.0))
    assert len(confetti.triangles(a, 30.0, (400.0, 300.0), 200.0, 800.0, 600.0, 1.0)[0]) == 0


def test_cannons_fire_from_both_bottom_corners_into_the_screen():
    field = confetti.make_field()
    x, y, _rot, _size, alpha = confetti.state(field, 0.9, (400.0, 300.0), 200.0,
                                              800.0, 600.0, 1.0)
    for src, side in ((confetti.SRC_LEFT, "left"), (confetti.SRC_RIGHT, "right")):
        live = (field.src == src) & (alpha > 0.0)
        assert live.any()
        assert np.median(y[live]) > 100.0
        xs = np.median(x[live])
        assert (xs < 400.0) if side == "left" else (xs > 400.0)


def test_asset_ships_and_decodes_off_the_main_thread():
    path = Path(sprite.asset_path())
    assert path.is_file() and path.stat().st_size < 3_500_000
    strip = sprite.FrameStrip(str(path))
    try:
        strip.request([0, 1, C.GIFT_OPEN[1]])
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline and strip.take(C.GIFT_OPEN[1]) is None:
            assert not strip.failed
            time.sleep(0.02)
        w, h = strip.size
        assert strip.count == C.GIFT_OPEN[1] + 1
        pixels = strip.take(C.GIFT_OPEN[1])
        assert pixels is not None and pixels.dtype == np.float32
        assert pixels.shape == (w * h * 4,)
        assert 0.0 <= pixels.min() and pixels.max() <= 1.0
        alpha = pixels[3::4]
        assert alpha.min() == 0.0 and alpha.max() == 1.0   # transparent around the box
    finally:
        strip.close()


def test_missing_asset_fails_closed():
    strip = sprite.FrameStrip("/nonexistent/gift.webp")
    deadline = time.monotonic() + 5.0
    while not strip.failed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert strip.failed and strip.take(0) is None


def test_decoder_thread_never_touches_bpy():
    tree = ast.parse(SPRITE_SRC.read_text())
    imports = {alias.name for node in ast.walk(tree)
               if isinstance(node, (ast.Import, ast.ImportFrom))
               for alias in node.names}
    modules = {node.module for node in ast.walk(tree)
               if isinstance(node, ast.ImportFrom) and node.module}
    assert "bpy" not in imports and "bpy" not in modules
