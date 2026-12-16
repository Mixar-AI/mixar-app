# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Motion for the present screen: pure functions of time (no ``bpy``).

Everything is a function of seconds since an event, so the drawing code holds
no animation state and a dropped frame never skips a beat. Sizes are in units
of the box size ``s`` so the scene scales with the host region.
"""

from __future__ import annotations

import math
import random
from typing import List, NamedTuple, Tuple

from .. import constants as C


class Pose(NamedTuple):
    dx: float      # offset, in box units
    dy: float
    rot: float     # degrees, counter-clockwise
    sx: float      # squash/stretch scale
    sy: float


REST = Pose(0.0, 0.0, 0.0, 1.0, 1.0)


def clamp01(x: float) -> float:
    return 0.0 if x <= 0.0 else 1.0 if x >= 1.0 else x


def ease_out_cubic(p: float) -> float:
    p = clamp01(p)
    return 1.0 - (1.0 - p) ** 3


def ease_out_back(p: float, overshoot: float = 1.7) -> float:
    p = clamp01(p) - 1.0
    return 1.0 + p * p * ((overshoot + 1.0) * p + overshoot)


def idle_pose(t: float) -> Pose:
    """Something inside is restless: a double knock every few seconds."""
    period = 2.8
    p = (t % period) / period
    if p < 0.10 or 0.18 <= p < 0.28:
        local = (p - (0.18 if p >= 0.18 else 0.0)) / 0.10
        hop = math.sin(math.pi * clamp01(local))
        height = 0.05 if p < 0.10 else 0.08
        side = -1.0 if p < 0.10 else 1.0
        return Pose(0.0, height * hop, side * 3.0 * hop,
                    1.0 - 0.04 * hop, 1.0 + 0.05 * hop)
    if 0.10 <= p < 0.18 or 0.28 <= p < 0.34:
        # Landing squash.
        start = 0.10 if p < 0.18 else 0.28
        land = clamp01((p - start) / 0.06)
        squash = math.sin(math.pi * land) * 0.06
        return Pose(0.0, 0.0, 0.0, 1.0 + squash, 1.0 - squash)
    # Breathing in between.
    breath = 0.012 * math.sin(2.0 * math.pi * t / 1.4)
    return Pose(0.0, 0.0, 0.0, 1.0 - breath * 0.5, 1.0 + breath)


def shake_pose(since_click: float, clicks: int) -> Pose:
    """A tug: a damped wiggle that grows with every click."""
    if since_click < 0.0 or since_click > 0.9:
        return REST
    amp = 5.0 + 4.0 * max(0, clicks)
    decay = math.exp(-5.5 * since_click)
    rot = amp * decay * math.sin(38.0 * since_click)
    jump = 0.06 * decay * abs(math.sin(19.0 * since_click))
    return Pose(0.0, jump, rot, 1.0 + 0.03 * decay, 1.0 - 0.03 * decay)


def rumble_pose(t: float) -> Pose:
    """Waiting on the claim: it rattles harder the longer it waits."""
    grow = min(1.0, 0.4 + t * 0.6)
    rot = grow * (3.2 * math.sin(53.0 * t) + 1.8 * math.sin(29.0 * t))
    dx = grow * 0.012 * math.sin(71.0 * t)
    dy = grow * 0.015 * abs(math.sin(23.0 * t))
    return Pose(dx, dy, rot, 1.0, 1.0)


def seam_glow(t: float) -> float:
    """Light leaking from under the lid while it rumbles (0..1)."""
    return clamp01(t / C.MIN_RUMBLE_S) * (0.75 + 0.25 * math.sin(14.0 * t))


def lid_flight(tb: float) -> Tuple[float, float, float, float]:
    """``(dx, dy, rot_deg, alpha)`` of the lid ``tb`` seconds after the burst."""
    if tb <= 0.0:
        return 0.0, 0.0, 0.0, 1.0
    dx = 0.9 * tb
    dy = 3.4 * tb - 4.6 * tb * tb
    rot = -260.0 * tb
    alpha = 1.0 - clamp01((tb - 0.7) / 0.35)
    return dx, dy, rot, alpha


def box_sink(tb: float) -> Tuple[float, float]:
    """``(dy, alpha)`` of the opened box as the card rises out of it: it
    settles a little lower and stays, so its coin pile shows under the card."""
    p = clamp01((tb - C.CARD_RISE_AT_S) / C.CARD_RISE_S)
    return -0.28 * ease_out_cubic(p), 1.0 - 0.15 * p


def card_rise(tb: float) -> float:
    """Card reveal progress (0..1), overshooting a touch as it lands."""
    return ease_out_back(clamp01((tb - C.CARD_RISE_AT_S) / C.CARD_RISE_S), 1.2)


def count_up(tb: float) -> float:
    """Amount count-up progress (0..1), starting as the card rises."""
    return clamp01((tb - C.CARD_RISE_AT_S - 0.1) / C.COUNT_UP_S)


# -- the rendered present (frame indices into assets/gift.webp) -------------

def _frames(seconds: float) -> int:
    return int(max(0.0, seconds) * C.GIFT_FPS)


def wrapped_frame(t: float) -> int:
    """Frame of the wrapped present *t* s after its first frame showed: it
    drops in once, then wiggles on a loop."""
    first, last = C.GIFT_INTRO
    n = _frames(t)
    if n <= last - first:
        return first + n
    loop_first, loop_last = C.GIFT_LOOP
    span = loop_last - loop_first + 1
    return loop_first + (n - (last - first + 1)) % span


def open_frame(tb: float) -> int:
    """Frame of the opening *tb* s after the burst; holds the last one."""
    first, last = C.GIFT_OPEN
    return min(last, first + _frames(tb))


def upcoming(frame: int, ahead: int, opening: bool) -> list:
    """The frames after *frame* that will be needed next, soonest first."""
    out = [frame]
    loop_first, loop_last = C.GIFT_LOOP
    for _ in range(ahead):
        n = out[-1] + 1
        if opening:
            n = min(n, C.GIFT_OPEN[1])
        elif n > loop_last:
            n = loop_first
        out.append(n)
    return list(dict.fromkeys(out))


def sprite_quad(ox: float, oy: float, s: float, size: Tuple[int, int],
                pose: Pose) -> list:
    """Corners (bl, br, tr, tl) of a frame placed so its box sits on (ox, oy)
    with body width *s*, then posed about the box's bottom centre."""
    k = s / C.GIFT_BODY_PX
    ax, ay = C.GIFT_ANCHOR
    w, h = size
    corners = ((-ax, -ay), (w - ax, -ay), (w - ax, h - ay), (-ax, h - ay))
    c, sn = math.cos(math.radians(pose.rot)), math.sin(math.radians(pose.rot))
    out = []
    for x, y in corners:
        x, y = x * k * pose.sx, y * k * pose.sy
        out.append((ox + pose.dx * s + x * c - y * sn, oy + pose.dy * s + x * sn + y * c))
    return out


def burst_rays(tb: float) -> Tuple[float, float]:
    """``(radius_scale, alpha)`` of the light burst behind the box."""
    grow = ease_out_cubic(tb / 0.5)
    fade = 1.0 - 0.6 * clamp01((tb - 0.5) / 1.2)
    return grow, fade


class Flake(NamedTuple):
    x: float       # 0..1 of the width
    y0: float      # 0..1 phase of the fall
    speed: float   # heights per second
    radius: float  # px at ui scale 1
    sway: float
    alpha: float


def make_snow(seed: int = 12, count: int = C.SNOW_FLAKES) -> List[Flake]:
    rng = random.Random(seed)
    flakes = []
    for _ in range(count):
        depth = rng.random()  # 0 far, 1 near: near flakes are bigger and faster
        flakes.append(Flake(
            x=rng.random(), y0=rng.random(),
            speed=0.035 + 0.07 * depth,
            radius=1.0 + 2.6 * depth,
            sway=rng.uniform(0.0, math.tau),
            alpha=0.25 + 0.55 * depth,
        ))
    return flakes


def flake_at(flake: Flake, t: float, width: float, height: float,
             scale: float = 1.0) -> Tuple[float, float, float, float]:
    """``(x, y, radius, alpha)`` in pixels inside a ``width × height`` region."""
    span = height + 20.0 * scale
    fall = (flake.y0 + flake.speed * t) % 1.0
    y = height + 10.0 * scale - fall * span
    x = flake.x * width + 14.0 * scale * math.sin(flake.sway + t * 0.9)
    return x, y, flake.radius * scale, flake.alpha


def twinkles(t: float, count: int = 6) -> List[Tuple[float, float, float]]:
    """``(angle, distance, intensity)`` of the sparkles teasing round the box."""
    out = []
    for i in range(count):
        cycle = 1.9 + 0.37 * i
        p = ((t + i * 0.61) % cycle) / cycle
        intensity = math.sin(math.pi * clamp01(p / 0.4)) if p < 0.4 else 0.0
        out.append((i * (math.tau / count) + 0.4 * math.sin(i * 7.1),
                    0.85 + 0.25 * ((i * 37) % 5) / 5.0, intensity))
    return out
