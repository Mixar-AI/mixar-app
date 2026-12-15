# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Where everything sits on the present screen (no ``bpy``, unit-tested).

Region-local pixels, origin bottom-left as Blender draws. One ``Stage`` per
frame; hit tests read the rectangles it holds.
"""

from __future__ import annotations

from typing import Dict, NamedTuple, Optional, Tuple

Rect = Tuple[float, float, float, float]   # xmin, ymin, xmax, ymax


class Stage(NamedTuple):
    w: float
    h: float
    s: float              # UI scale
    box_size: float
    ox: float             # box origin: bottom centre of the body
    oy: float
    eyebrow_y: float
    headline_y: float
    teaser_y: float
    close: Rect           # "Not now"
    card: Rect            # settled reveal / error card


def inside(rect: Optional[Rect], x: float, y: float) -> bool:
    return rect is not None and rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def compute(w: float, h: float, s: float, close_w: float, top_inset: float = 0.0) -> Stage:
    """Lay the stage out for a ``w × h`` region at UI scale *s*.

    *top_inset* is the height of headers overlapping the region's top (Zen's
    floating toolbar): nothing interactive is placed under them.
    """
    s = max(0.5, float(s))
    top = h - max(0.0, min(float(top_inset), h * 0.4))
    box = max(110.0 * s, min(min(w, h) * 0.30, 250.0 * s))
    eyebrow_y = top - max(56.0 * s, top * 0.12)
    headline_y = eyebrow_y - 46.0 * s
    oy = min(h * 0.30, headline_y - 36.0 * s - box * 1.02)
    oy = max(64.0 * s, oy)
    margin = 22.0 * s
    close_h = 30.0 * s
    close = (w - margin - close_w, top - margin - close_h, w - margin, top - margin)
    cw = min(470.0 * s, w - 48.0 * s)
    ch = min(356.0 * s, top - 48.0 * s)
    cy = min(h * 0.5, top - 24.0 * s - ch * 0.5)
    card = (w * 0.5 - cw * 0.5, cy - ch * 0.5, w * 0.5 + cw * 0.5, cy + ch * 0.5)
    return Stage(w=w, h=h, s=s, box_size=box, ox=w * 0.5, oy=oy,
                 eyebrow_y=eyebrow_y, headline_y=headline_y,
                 teaser_y=oy - 46.0 * s, close=close, card=card)


def box_rect(stage: Stage) -> Rect:
    """The clickable present: the body, lid and bow, with a little slack."""
    b = stage.box_size
    return (stage.ox - 0.62 * b, stage.oy - 0.05 * b,
            stage.ox + 0.62 * b, stage.oy + 1.05 * b)


def card_at(stage: Stage, rise: float) -> Rect:
    """The card *rise* (0..1, may overshoot) of the way out of the box."""
    x0, y0, x1, y1 = stage.card
    cw, ch = x1 - x0, y1 - y0
    scale = 0.55 + 0.45 * rise
    start_cy = stage.oy + stage.box_size * 0.6
    end_cy = (y0 + y1) * 0.5
    cy = start_cy + (end_cy - start_cy) * rise
    cx = (x0 + x1) * 0.5
    return (cx - cw * scale * 0.5, cy - ch * scale * 0.5,
            cx + cw * scale * 0.5, cy + ch * scale * 0.5)


def card_buttons(card: Rect, s: float, labels: Tuple[float, float]) -> Dict[str, Rect]:
    """The two buttons along the card's bottom: primary right, secondary left.

    *labels* are the text widths of (primary, secondary).
    """
    x0, y0, x1, _y1 = card
    pad = 24.0 * s
    bh = 38.0 * s
    gap = 10.0 * s
    by = y0 + pad + 22.0 * s
    primary_w = max(150.0 * s, labels[0] + 40.0 * s)
    secondary_w = max(120.0 * s, labels[1] + 32.0 * s)
    total = primary_w + gap + secondary_w
    room = (x1 - x0) - 2.0 * pad
    if total > room:
        shrink = room / total
        primary_w, secondary_w, gap = primary_w * shrink, secondary_w * shrink, gap * shrink
    left = (x0 + x1) * 0.5 - (primary_w + gap + secondary_w) * 0.5
    secondary = (left, by, left + secondary_w, by + bh)
    primary = (secondary[2] + gap, by, secondary[2] + gap + primary_w, by + bh)
    return {"primary": primary, "secondary": secondary}


def to_window(rect: Rect, region_x: float, region_y: float) -> Rect:
    return (rect[0] + region_x, rect[1] + region_y,
            rect[2] + region_x, rect[3] + region_y)
