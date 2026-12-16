# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Confetti for the burst: pure numpy, no ``bpy`` (unit-tested).

Three sources fire when the lid pops: a fountain out of the box, a cannon
from each bottom corner of the region, and a slow rain from the top. Every
piece is a function of seconds since the burst, so a dropped frame never
skips a beat, and the whole field becomes one triangle array per frame
(hundreds of pieces cost one batch, not hundreds of Python calls).
"""

from __future__ import annotations

from typing import NamedTuple, Tuple

import numpy as np

from .. import constants as C

SRC_BOX, SRC_LEFT, SRC_RIGHT, SRC_RAIN = 0, 1, 2, 3

#: The lid pops this long after the burst starts (frame 56 of the render).
POP_S = 3.0 / C.GIFT_FPS


class Field(NamedTuple):
    src: np.ndarray      # source per piece
    a: np.ndarray        # launch speed x (box: box units/s, others: heights/s)
    b: np.ndarray        # launch speed y, or the rain's x position (0..1)
    spin: np.ndarray     # degrees per second
    size: np.ndarray     # box pieces: box units; others: px at UI scale 1
    color: np.ndarray    # index into C.CONFETTI_COLORS
    ribbon: np.ndarray   # long thin streamer, or a square-ish fleck
    phase: np.ndarray
    delay: np.ndarray    # seconds after the pop


def make_field(seed: int = 25) -> Field:
    rng = np.random.default_rng(seed)
    parts = []

    def add(src, count, a, b, size, delay):
        parts.append((np.full(count, src), a, b, size, delay))

    n = C.CONFETTI_PIECES
    angle = rng.uniform(np.radians(25.0), np.radians(155.0), n)
    speed = rng.uniform(2.4, 5.6, n)
    add(SRC_BOX, n, np.cos(angle) * speed * 1.35, np.sin(angle) * speed,
        rng.uniform(0.03, 0.07, n), rng.uniform(0.0, 0.25, n))
    for src, sign in ((SRC_LEFT, 1.0), (SRC_RIGHT, -1.0)):
        m = C.CONFETTI_CANNON_PIECES
        angle = rng.uniform(np.radians(52.0), np.radians(80.0), m)
        speed = rng.uniform(1.25, 1.95, m)
        add(src, m, sign * np.cos(angle) * speed, np.sin(angle) * speed,
            rng.uniform(6.0, 12.0, m), rng.uniform(0.05, 0.3, m))
    r = C.CONFETTI_RAIN_PIECES
    add(SRC_RAIN, r, rng.uniform(0.10, 0.22, r), rng.uniform(0.0, 1.0, r),
        rng.uniform(5.0, 10.0, r), rng.uniform(0.2, 2.2, r))

    src = np.concatenate([p[0] for p in parts]).astype(np.int8)
    total = len(src)
    return Field(
        src=src,
        a=np.concatenate([p[1] for p in parts]),
        b=np.concatenate([p[2] for p in parts]),
        spin=rng.uniform(-760.0, 760.0, total),
        size=np.concatenate([p[3] for p in parts]),
        color=rng.integers(0, len(C.CONFETTI_COLORS), total),
        ribbon=rng.random(total) < 0.35,
        phase=rng.uniform(0.0, np.pi * 2.0, total),
        delay=np.concatenate([p[4] for p in parts]),
    )


def _smoothstep_out(t: np.ndarray, start: float, length: float) -> np.ndarray:
    return 1.0 - np.clip((t - start) / length, 0.0, 1.0)


def state(field: Field, tb: float, box_xy: Tuple[float, float], box_px: float,
          w: float, h: float, scale: float):
    """Per-piece ``(x, y, rot_deg, size_px, alpha)`` in region pixels."""
    t = np.maximum(0.0, tb - POP_S - field.delay)
    live = tb - POP_S - field.delay > 0.0
    x = np.zeros_like(t)
    y = np.zeros_like(t)
    alpha = np.zeros_like(t)
    size = np.where(field.src == SRC_BOX, field.size * box_px, field.size * scale)

    box = field.src == SRC_BOX
    drag = 1.0 - np.exp(-1.6 * t)
    bx = field.a / 1.6 * drag + 0.12 * np.sin(field.phase + t * 5.0) * t
    by = field.b / 1.6 * drag - 1.2 * t * t
    x = np.where(box, box_xy[0] + bx * box_px, x)
    y = np.where(box, box_xy[1] + by * box_px, y)
    alpha = np.where(box, _smoothstep_out(t, 2.4, 1.3), alpha)

    cannon = (field.src == SRC_LEFT) | (field.src == SRC_RIGHT)
    cdrag = 1.0 - np.exp(-1.3 * t)
    start_x = np.where(field.src == SRC_LEFT, 0.0, w)
    cx = start_x + field.a / 1.3 * cdrag * h + 10.0 * scale * np.sin(field.phase + t * 4.0)
    cy = field.b / 1.3 * cdrag * h - 0.32 * t * t * h
    x = np.where(cannon, cx, x)
    y = np.where(cannon, cy, y)
    alpha = np.where(cannon, _smoothstep_out(t, 2.6, 1.4), alpha)

    rain = field.src == SRC_RAIN
    rx = field.b * w + 18.0 * scale * np.sin(field.phase + t * 1.7)
    ry = h + 20.0 * scale - field.a * h * t
    x = np.where(rain, rx, x)
    y = np.where(rain, ry, y)
    alpha = np.where(rain, np.where(ry < -20.0 * scale, 0.0, 0.9), alpha)

    alpha = np.where(live, alpha, 0.0)
    rot = field.spin * t
    return x, y, rot, size, alpha


def triangles(field: Field, tb: float, box_xy: Tuple[float, float], box_px: float,
              w: float, h: float, scale: float, fade: float = 1.0):
    """``(pos (n, 2), col (n, 4))`` float32 triangle lists of the visible pieces."""
    x, y, rot, size, alpha = state(field, tb, box_xy, box_px, w, h, scale)
    keep = alpha > 0.0
    if not np.any(keep):
        return np.zeros((0, 2), np.float32), np.zeros((0, 4), np.float32)
    x, y, rot, size, alpha = x[keep], y[keep], rot[keep], size[keep], alpha[keep]
    ribbon, phase = field.ribbon[keep], field.phase[keep]
    # Flutter: the visible width swings as the piece tumbles.
    rad = np.radians(rot)
    flutter = 0.35 + 0.65 * np.abs(np.cos(rad * 1.7 + phase))
    hw = size * np.where(ribbon, 2.2, 1.0) * flutter * 0.5
    hh = size * np.where(ribbon, 0.35, 0.6) * 0.5
    c, s = np.cos(rad), np.sin(rad)
    corners = ((-1, -1), (1, -1), (1, 1), (-1, -1), (1, 1), (-1, 1))
    pos = np.empty((len(x), 6, 2), np.float32)
    for k, (ux, uy) in enumerate(corners):
        px, py = ux * hw, uy * hh
        pos[:, k, 0] = x + px * c - py * s
        pos[:, k, 1] = y + px * s + py * c
    palette = np.asarray(C.CONFETTI_COLORS, np.float32)
    col = palette[field.color[keep]].copy()
    col[:, 3] *= (alpha * max(0.0, min(1.0, fade))).astype(np.float32)
    col = np.repeat(col[:, None, :], 6, axis=1)
    return pos.reshape(-1, 2), col.reshape(-1, 4)
