# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The stage of the present screen: backdrop, snow, the box, light, confetti.

The present is the rendered gift (``core/sprite.py``); the box drawn here is
its fallback when the frames cannot be decoded. That box is built in box
units with its origin at the bottom centre of the body: body
``x ∈ [-0.5, 0.5], y ∈ [0, 0.72]``, lid ``y ∈ [0.72, 0.9]``, bow above.
"""

from __future__ import annotations

import math
from typing import NamedTuple

from .. import constants as C
from . import anim, confetti
from .gfx import (
    Geo, ellipse_points, flush_arrays, mix, rect_points, rounded_rect_points, text,
    transform, with_alpha,
)

BODY_TOP = 0.72
LID_TOP = 0.90
LID_CENTER = (0.0, 0.81)
RIBBON_W = 0.075
CREAM = (0.96, 0.93, 0.84, 1.0)


class BoxState(NamedTuple):
    pose: anim.Pose
    lid: tuple          # (dx, dy, rot, alpha) in box units, from anim.lid_flight
    opened: bool
    seam: float         # 0..1 light leaking under the lid
    body_dy: float      # sink after the burst
    body_alpha: float
    hover: float        # 0..1 hover glow


def draw_backdrop(geo: Geo, w: float, h: float, cx: float, cy: float,
                  radius: float, glow: float, alpha: float) -> None:
    """Dim the host region and light a warm spotlight behind the present."""
    top = with_alpha(C.BACKDROP, alpha)
    bottom = with_alpha((0.02, 0.03, 0.025, C.BACKDROP[3]), alpha)
    geo.quad(rect_points(0.0, 0.0, w, h), (bottom, bottom, top, top))
    warm = with_alpha((0.55, 0.38, 0.12, 1.0), 0.20 * glow * alpha)
    geo.poly(ellipse_points(cx, cy, radius, radius * 0.85, segments=40),
             with_alpha(warm, 0.0), warm)


def draw_snow(geo: Geo, flakes, t: float, w: float, h: float, scale: float,
              alpha: float) -> None:
    for flake in flakes:
        x, y, r, a = anim.flake_at(flake, t, w, h, scale)
        col = (0.95, 0.97, 1.0, a * alpha)
        geo.poly(ellipse_points(x, y, r, r, segments=8), with_alpha(col, 0.25), col)


def draw_rays(geo: Geo, cx: float, cy: float, length: float, t: float,
              alpha: float, count: int = 14) -> None:
    """Rotating light rays out of the opened box."""
    if alpha <= 0.0:
        return
    base = with_alpha(C.GOLD, 0.30 * alpha)
    tip = with_alpha(C.GOLD, 0.0)
    for i in range(count):
        a = math.tau * i / count + t * 0.25
        half = math.tau / count * 0.22
        far = length * (0.85 + 0.15 * math.sin(i * 2.3 + t * 2.0))
        p1 = (cx + math.cos(a - half) * far, cy + math.sin(a - half) * far)
        p2 = (cx + math.cos(a + half) * far, cy + math.sin(a + half) * far)
        geo.tri((cx, cy), p1, p2, base, tip, tip)
    halo = with_alpha((1.0, 0.92, 0.70, 1.0), 0.45 * alpha)
    geo.poly(ellipse_points(cx, cy, length * 0.35, length * 0.35, segments=32),
             with_alpha(halo, 0.0), halo)


def _body(geo: Geo, ox: float, oy: float, s: float, pose: anim.Pose, alpha: float,
          hover: float, opened: bool) -> None:
    def xf(points):
        return transform(points, ox + pose.dx * s, oy + pose.dy * s, s,
                         pose.rot, pose.sx, pose.sy)

    shade = with_alpha(C.PAPER_SHADE, alpha)
    paper = with_alpha(mix(C.PAPER, C.PAPER_LIGHT, 0.35 * hover), alpha)
    geo.quad(xf(rect_points(-0.5, 0.0, 0.5, BODY_TOP)), (shade, shade, paper, paper))
    # Wrapping-paper polka dots.
    dot = with_alpha(C.PAPER_LIGHT, 0.55 * alpha)
    for row in range(4):
        for col in range(5):
            u = -0.40 + col * 0.2 + (0.1 if row % 2 else 0.0)
            v = 0.09 + row * 0.17
            if abs(u) < RIBBON_W + 0.04 or u > 0.45:
                continue
            geo.poly(xf(ellipse_points(u, v, 0.028, 0.028, segments=10)), dot)
    # Side shading for depth.
    geo.quad(xf(rect_points(0.36, 0.0, 0.5, BODY_TOP)),
             (with_alpha((0, 0, 0, 0.0), alpha), with_alpha((0, 0, 0, 0.22), alpha),
              with_alpha((0, 0, 0, 0.22), alpha), with_alpha((0, 0, 0, 0.0), alpha)))
    if opened:
        inside = with_alpha((0.10, 0.02, 0.03, 1.0), alpha)
        geo.poly(xf(rect_points(-0.47, BODY_TOP - 0.06, 0.47, BODY_TOP)), inside)
    gold = with_alpha(C.GOLD, alpha)
    deep = with_alpha(C.GOLD_DEEP, alpha)
    geo.quad(xf(rect_points(-RIBBON_W, 0.0, RIBBON_W, BODY_TOP)), (deep, deep, gold, gold))


def _lid(geo: Geo, ox: float, oy: float, s: float, pose: anim.Pose, lid: tuple,
         hover: float) -> None:
    ldx, ldy, lrot, lalpha = lid
    if lalpha <= 0.0:
        return

    def xf(points):
        # Fly about the lid's own centre, then follow the box's pose.
        moved = transform(points, LID_CENTER[0] + ldx, LID_CENTER[1] + ldy, 1.0, lrot)
        return transform(moved, ox + pose.dx * s, oy + pose.dy * s, s,
                         pose.rot, pose.sx, pose.sy)

    def local(points):
        return [(x - LID_CENTER[0], y - LID_CENTER[1]) for x, y in points]

    lo = with_alpha(C.PAPER, lalpha)
    hi = with_alpha(mix(C.PAPER_LIGHT, (1, 1, 1, 1), 0.12 + 0.15 * hover), lalpha)
    geo.quad(xf(local(rect_points(-0.56, BODY_TOP, 0.56, LID_TOP))), (lo, lo, hi, hi))
    rim = with_alpha((0, 0, 0, 0.25), lalpha)
    geo.poly(xf(local(rect_points(-0.56, BODY_TOP, 0.56, BODY_TOP + 0.018))), rim)
    gold = with_alpha(C.GOLD, lalpha)
    deep = with_alpha(C.GOLD_DEEP, lalpha)
    geo.quad(xf(local(rect_points(-RIBBON_W, BODY_TOP, RIBBON_W, LID_TOP))),
             (deep, deep, gold, gold))
    # Bow: two loops, two tails, a knot.
    for side in (-1.0, 1.0):
        geo.poly(xf(local(ellipse_points(side * 0.14, LID_TOP + 0.075, 0.15, 0.075,
                                         rot_deg=side * 28.0))), gold)
        geo.poly(xf(local(ellipse_points(side * 0.13, LID_TOP + 0.075, 0.075, 0.032,
                                         rot_deg=side * 28.0))), deep)
        tail = xf(local([(0.0, LID_TOP + 0.02), (side * 0.17, LID_TOP - 0.10),
                         (side * 0.11, LID_TOP - 0.12)]))
        geo.tri(tail[0], tail[1], tail[2], gold, deep, deep)
    geo.poly(xf(local(ellipse_points(0.0, LID_TOP + 0.045, 0.055, 0.05))), gold,
             with_alpha((1.0, 0.92, 0.6, 1.0), lalpha))


def _tag(geo: Geo, ox: float, oy: float, s: float, pose: anim.Pose,
         tag_w: float, alpha: float) -> None:
    rot = pose.rot - 14.0
    anchor = transform([(0.08, LID_TOP)], ox + pose.dx * s, oy + pose.dy * s, s,
                       pose.rot, pose.sx, pose.sy)[0]
    corner = transform([(0.30, 0.47)], ox + pose.dx * s, oy + pose.dy * s, s,
                       pose.rot, pose.sx, pose.sy)[0]
    geo.line(anchor, corner, max(1.0, 0.006 * s), with_alpha(C.GOLD_DEEP, alpha))
    card = rounded_rect_points(0.0, -0.075, tag_w, 0.075, 0.025, segments=3)
    pts = transform(card, corner[0], corner[1], s, rot)
    geo.poly(pts, with_alpha(CREAM, alpha))
    hole = transform([(0.03, 0.0)], corner[0], corner[1], s, rot)[0]
    geo.poly(ellipse_points(hole[0], hole[1], 0.012 * s, 0.012 * s, segments=8),
             with_alpha(C.GOLD_DEEP, alpha))


def tag_text_origin(ox: float, oy: float, s: float, pose: anim.Pose,
                    px: float) -> tuple:
    corner = transform([(0.30, 0.47)], ox + pose.dx * s, oy + pose.dy * s, s,
                       pose.rot, pose.sx, pose.sy)[0]
    rot = pose.rot - 14.0
    start = transform([(0.055, -px * 0.36 / s)], corner[0], corner[1], s, rot)[0]
    return start[0], start[1], rot


def draw_box(geo: Geo, ox: float, oy: float, s: float, state: BoxState,
             tag_w: float) -> None:
    pose = state.pose
    lift = max(0.0, pose.dy)
    shadow = with_alpha((0.0, 0.0, 0.0, 0.42), state.body_alpha * (1.0 - lift * 3.0))
    geo.poly(ellipse_points(ox + pose.dx * s, oy - 0.015 * s,
                            0.62 * s * (1.0 - lift), 0.07 * s, segments=32),
             with_alpha(shadow, 0.0), shadow)
    body_pose = pose._replace(dy=pose.dy + state.body_dy)
    _body(geo, ox, oy, s, body_pose, state.body_alpha, state.hover, state.opened)
    if state.seam > 0.0 and not state.opened:
        glow = with_alpha((1.0, 0.88, 0.55, 1.0), state.seam)
        seam = transform(rect_points(-0.56, BODY_TOP - 0.01, 0.56, BODY_TOP + 0.03),
                         ox + pose.dx * s, oy + pose.dy * s, s, pose.rot,
                         pose.sx, pose.sy)
        geo.quad(seam, (with_alpha(glow, 0.0), with_alpha(glow, 0.0), glow, glow))
    if not state.opened:
        _tag(geo, ox, oy, s, pose, tag_w, state.body_alpha)
    _lid(geo, ox, oy, s, pose, state.lid, state.hover)


def draw_tag_text(ox: float, oy: float, s: float, state: BoxState, label: str,
                  px: float) -> None:
    if state.opened:
        return
    x, y, rot = tag_text_origin(ox, oy, s, state.pose, px)
    text(x, y, label, px, with_alpha((0.35, 0.12, 0.10, 1.0), state.body_alpha),
         rotation_deg=rot)


def draw_confetti(field, tb: float, box_xy, box_px: float, w: float, h: float,
                  scale: float, fade: float) -> None:
    """Every visible piece of the burst in one batch."""
    pos, col = confetti.triangles(field, tb, box_xy, box_px, w, h, scale, fade)
    if not len(pos):
        return
    flush_arrays(pos, col)


def draw_gift_shadow(geo: Geo, ox: float, oy: float, s: float, alpha: float,
                     width: float = 0.62) -> None:
    """A soft contact shadow under the rendered present."""
    shadow = with_alpha((0.0, 0.0, 0.0, 0.45), alpha)
    geo.poly(ellipse_points(ox, oy + 0.02 * s, width * s, 0.08 * s, segments=32),
             with_alpha(shadow, 0.0), shadow)


def draw_twinkles(geo: Geo, ox: float, oy: float, s: float, t: float,
                  alpha: float) -> None:
    """Four-point sparkles popping up around the wrapped box."""
    cy = oy + 0.45 * s
    for angle, dist, intensity in anim.twinkles(t):
        if intensity <= 0.0:
            continue
        x = ox + math.cos(angle) * dist * s
        y = cy + math.sin(angle) * dist * 0.8 * s
        r = 0.05 * s * intensity
        col = with_alpha((1.0, 0.93, 0.70, 1.0), intensity * alpha)
        thin = r * 0.22
        geo.poly([(x, y + r), (x + thin, y + thin), (x + r, y), (x + thin, y - thin),
                  (x, y - r), (x - thin, y - thin), (x - r, y), (x - thin, y + thin)],
                 with_alpha(col, 0.6), col)
