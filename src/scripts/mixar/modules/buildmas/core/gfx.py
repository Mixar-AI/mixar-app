# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Drawing primitives for the present screen.

One ``Geo`` collects coloured triangles and flushes them as a single
``SMOOTH_COLOR`` batch, so a frame of snow, box and confetti is a handful of
draw calls. Text goes through ``blf`` with a measurement fallback for the
test mocks. Runs only inside a POST_PIXEL callback.
"""

from __future__ import annotations

import math
from typing import Iterable, List, Sequence, Tuple

import blf
import gpu
from gpu_extras.batch import batch_for_shader

FONT_ID = 0
Point = Tuple[float, float]
Color = Tuple[float, float, float, float]

_shader = None


def _get_shader():
    global _shader
    if _shader is None:
        _shader = gpu.shader.from_builtin('SMOOTH_COLOR')
    return _shader


def with_alpha(color: Color, alpha: float) -> Color:
    return (color[0], color[1], color[2], color[3] * max(0.0, min(1.0, alpha)))


def mix(a: Color, b: Color, t: float) -> Color:
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(4))  # type: ignore[return-value]


def transform(points: Iterable[Point], ox: float, oy: float, scale: float,
              rot_deg: float = 0.0, sx: float = 1.0, sy: float = 1.0,
              pivot: Point = (0.0, 0.0)) -> List[Point]:
    """Box-unit points → pixels: squash about *pivot*, rotate, scale, move."""
    c, s = math.cos(math.radians(rot_deg)), math.sin(math.radians(rot_deg))
    px, py = pivot
    out = []
    for x, y in points:
        x, y = (x - px) * sx, (y - py) * sy
        out.append((ox + (x * c - y * s + px) * scale, oy + (x * s + y * c + py) * scale))
    return out


def rect_points(x0: float, y0: float, x1: float, y1: float) -> List[Point]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def ellipse_points(cx: float, cy: float, rx: float, ry: float,
                   rot_deg: float = 0.0, segments: int = 28) -> List[Point]:
    c, s = math.cos(math.radians(rot_deg)), math.sin(math.radians(rot_deg))
    pts = []
    for i in range(segments):
        a = math.tau * i / segments
        x, y = math.cos(a) * rx, math.sin(a) * ry
        pts.append((cx + x * c - y * s, cy + x * s + y * c))
    return pts


def rounded_rect_points(x0: float, y0: float, x1: float, y1: float, r: float,
                        segments: int = 5) -> List[Point]:
    r = max(0.0, min(r, (x1 - x0) * 0.5, (y1 - y0) * 0.5))
    if r <= 0.0:
        return rect_points(x0, y0, x1, y1)
    pts = []
    corners = ((x1 - r, y0 + r, -90.0), (x1 - r, y1 - r, 0.0),
               (x0 + r, y1 - r, 90.0), (x0 + r, y0 + r, 180.0))
    for cx, cy, start in corners:
        for i in range(segments + 1):
            a = math.radians(start + 90.0 * i / segments)
            pts.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
    return pts


class Geo:
    """Triangles with per-vertex colour, flushed in one batch."""

    def __init__(self) -> None:
        self.pos: List[Point] = []
        self.col: List[Color] = []
        self.idx: List[Tuple[int, int, int]] = []

    def poly(self, points: Sequence[Point], color: Color,
             center_color: Color = None) -> None:
        """A convex polygon as a fan; *center_color* makes a radial gradient."""
        if len(points) < 3 or color[3] <= 0.0 and (center_color is None
                                                    or center_color[3] <= 0.0):
            return
        cx = sum(p[0] for p in points) / len(points)
        cy = sum(p[1] for p in points) / len(points)
        base = len(self.pos)
        self.pos.append((cx, cy))
        self.col.append(center_color or color)
        self.pos.extend(points)
        self.col.extend([color] * len(points))
        n = len(points)
        for i in range(n):
            self.idx.append((base, base + 1 + i, base + 1 + (i + 1) % n))

    def quad(self, points: Sequence[Point], colors: Sequence[Color]) -> None:
        """Four points with one colour each (vertical gradients, rays)."""
        base = len(self.pos)
        self.pos.extend(points[:4])
        self.col.extend(colors[:4])
        self.idx.append((base, base + 1, base + 2))
        self.idx.append((base, base + 2, base + 3))

    def tri(self, a: Point, b: Point, c: Point, ca: Color, cb: Color = None,
            cc: Color = None) -> None:
        base = len(self.pos)
        self.pos.extend((a, b, c))
        self.col.extend((ca, cb or ca, cc or ca))
        self.idx.append((base, base + 1, base + 2))

    def line(self, a: Point, b: Point, width: float, color: Color) -> None:
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length <= 0.0:
            return
        nx, ny = -dy / length * width * 0.5, dx / length * width * 0.5
        self.quad(((a[0] + nx, a[1] + ny), (a[0] - nx, a[1] - ny),
                   (b[0] - nx, b[1] - ny), (b[0] + nx, b[1] + ny)), (color,) * 4)

    def flush(self) -> None:
        if not self.idx:
            return
        shader = _get_shader()
        batch = batch_for_shader(shader, 'TRIS', {"pos": self.pos, "color": self.col},
                                 indices=self.idx)
        gpu.state.blend_set('ALPHA')
        shader.bind()
        batch.draw(shader)
        gpu.state.blend_set('NONE')
        self.pos, self.col, self.idx = [], [], []


def flush_arrays(pos, col) -> None:
    """Draw ready-made triangle lists (``(n, 2)`` positions, ``(n, 4)`` colours)."""
    shader = _get_shader()
    batch = batch_for_shader(shader, 'TRIS', {"pos": pos, "color": col})
    gpu.state.blend_set('ALPHA')
    shader.bind()
    batch.draw(shader)
    gpu.state.blend_set('NONE')


# -- text ---------------------------------------------------------------------

def text_width(text: str, px: float) -> float:
    if not text:
        return 0.0
    try:
        blf.size(FONT_ID, max(1, int(px)))
        w = float(blf.dimensions(FONT_ID, text)[0])
        if math.isfinite(w) and w > 0.0:
            return w
    except Exception:  # noqa: BLE001 — mocked blf in tests
        pass
    return len(text) * px * 0.55


def fit(text: str, px: float, max_w: float) -> str:
    """*text*, ellipsised to fit *max_w*."""
    if text_width(text, px) <= max_w:
        return text
    while text and text_width(text + "…", px) > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(text: str, px: float, max_w: float, max_lines: int = 3) -> List[str]:
    lines: List[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if current and text_width(trial, px) > max_w:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fit(lines[-1] + " …", px, max_w)
    return lines


def text(x: float, y: float, value: str, px: float, color: Color,
         shadow: bool = False, rotation_deg: float = 0.0) -> None:
    if not value or color[3] <= 0.0:
        return
    blf.size(FONT_ID, max(1, int(px)))
    rotate = abs(rotation_deg) > 0.01
    if rotate:
        blf.enable(FONT_ID, blf.ROTATION)
        blf.rotation(FONT_ID, math.radians(rotation_deg))
    if shadow:
        blf.enable(FONT_ID, blf.SHADOW)
        blf.shadow(FONT_ID, 5, 0.0, 0.0, 0.0, 0.55 * color[3])
        blf.shadow_offset(FONT_ID, 0, -2)
    blf.color(FONT_ID, *color)
    blf.position(FONT_ID, float(x), float(y), 0.0)
    blf.draw(FONT_ID, value)
    if shadow:
        blf.disable(FONT_ID, blf.SHADOW)
    if rotate:
        blf.disable(FONT_ID, blf.ROTATION)


def text_centered(cx: float, y: float, value: str, px: float, color: Color,
                  shadow: bool = False) -> None:
    text(cx - text_width(value, px) * 0.5, y, value, px, color, shadow)


def text_spaced(cx: float, y: float, value: str, px: float, color: Color,
                spacing: float) -> None:
    """Letter-spaced small caps-style eyebrow, centred on *cx*."""
    widths = [text_width(ch, px) for ch in value]
    total = sum(widths) + spacing * max(0, len(value) - 1)
    x = cx - total * 0.5
    for ch, w in zip(value, widths):
        text(x, y, ch, px, color)
        x += w + spacing
