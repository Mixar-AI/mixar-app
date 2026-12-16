# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Words and buttons of the present screen: the headline over the wrapped
box, "Not now", the reveal card that rises out of the box and the error card.

Each ``draw_*`` returns the hit targets it drew (region-local rects) so the
session hit-tests exactly what is on screen.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Dict, Optional

from .. import constants as C
from . import gfx, layout, texts
from . import offer as offer_mod
from .gfx import Geo, rounded_rect_points, with_alpha

Targets = Dict[str, layout.Rect]


def close_width(s: float) -> float:
    return gfx.text_width(texts.not_now(), 13.0 * s) + 26.0 * s


def _button(geo: Geo, rect, label: str, s: float, alpha: float, primary: bool,
            hover: bool) -> None:
    x0, y0, x1, y1 = rect
    r = (y1 - y0) * 0.5
    if primary:
        lo = with_alpha(C.GREEN_HOVER if hover else C.GREEN, alpha)
        hi = with_alpha(gfx.mix(C.GREEN_HOVER, C.FOCUS, 0.35 if hover else 0.15), alpha)
        pts = rounded_rect_points(x0, y0, x1, y1, r)
        geo.poly(pts, lo, hi)
    else:
        edge = with_alpha(C.FOCUS if hover else C.CARD_EDGE, alpha)
        geo.poly(rounded_rect_points(x0, y0, x1, y1, r), edge)
        inset = 1.5 * s
        fill = with_alpha((0.12, 0.14, 0.12, 1.0) if hover else C.CARD, alpha)
        geo.poly(rounded_rect_points(x0 + inset, y0 + inset, x1 - inset, y1 - inset,
                                     r - inset), fill)
    geo.flush()
    px = 14.0 * s
    gfx.text_centered((x0 + x1) * 0.5, (y0 + y1) * 0.5 - px * 0.36,
                      gfx.fit(label, px, x1 - x0 - 16.0 * s), px,
                      with_alpha(gfx.mix(C.TEXT, (1, 1, 1, 1), 0.5) if primary else C.TEXT,
                                 alpha))


def draw_close(geo: Geo, stage: layout.Stage, alpha: float, hover: bool) -> Targets:
    x0, y0, x1, y1 = stage.close
    s = stage.s
    fill = with_alpha((1.0, 1.0, 1.0, 0.10 if hover else 0.05), alpha)
    geo.poly(rounded_rect_points(x0, y0, x1, y1, (y1 - y0) * 0.5), fill)
    geo.flush()
    px = 13.0 * s
    gfx.text_centered((x0 + x1) * 0.5, (y0 + y1) * 0.5 - px * 0.36, texts.not_now(), px,
                      with_alpha(C.TEXT if hover else C.TEXT_MUTED, alpha))
    return {"close": stage.close}


def draw_wrapped_words(stage: layout.Stage, offer: offer_mod.Offer, clicks: int,
                       opening: bool, alpha: float, t: float) -> None:
    s = stage.s
    gfx.text_spaced(stage.ox, stage.eyebrow_y, texts.eyebrow(offer), 12.0 * s,
                    with_alpha(C.GOLD, alpha), 2.6 * s)
    px = 30.0 * s
    title = gfx.fit(texts.headline(offer), px, stage.w - 48.0 * s)
    gfx.text_centered(stage.ox, stage.headline_y, title, px, with_alpha(C.TEXT, alpha),
                      shadow=True)
    # The teaser breathes so the eye goes back to the box.
    pulse = 0.75 + 0.25 * math.sin(t * 3.2)
    gfx.text_centered(stage.ox, stage.teaser_y, texts.teaser(clicks, opening), 16.0 * s,
                      with_alpha(C.GOLD, alpha * pulse))
    if not opening and clicks == 0:
        gfx.text_centered(stage.ox, stage.teaser_y - 24.0 * s, texts.keys_hint(),
                          12.0 * s, with_alpha(C.TEXT_MUTED, alpha * 0.8))


def _card_shell(geo: Geo, rect, s: float, alpha: float) -> None:
    x0, y0, x1, y1 = rect
    r = 18.0 * s
    glow = with_alpha(C.GOLD, 0.16 * alpha)
    geo.poly(rounded_rect_points(x0 - 10 * s, y0 - 10 * s, x1 + 10 * s, y1 + 10 * s,
                                 r + 10 * s), with_alpha(glow, 0.0), glow)
    geo.poly(rounded_rect_points(x0, y0, x1, y1, r), with_alpha(C.CARD_EDGE, alpha))
    geo.poly(rounded_rect_points(x0 + 1.5 * s, y0 + 1.5 * s, x1 - 1.5 * s,
                                 y1 - 1.5 * s, r - 1.5 * s), with_alpha(C.CARD, alpha))
    # A gold ribbon band across the top, like the box it came out of.
    band = with_alpha(C.GOLD_DEEP, 0.55 * alpha)
    geo.poly(rounded_rect_points((x0 + x1) * 0.5 - 34 * s, y1 - 5 * s,
                                 (x0 + x1) * 0.5 + 34 * s, y1 + 5 * s, 5 * s), band)


def draw_reveal(geo: Geo, stage: layout.Stage, offer: offer_mod.Offer, rise: float,
                count_progress: float, today: dt.date, hover: Optional[str],
                alpha: float) -> Targets:
    """The card with the amount, the melt countdown, today's prompt and the
    two buttons. The card fades in as it leaves the box (nothing before it
    starts rising); content fades in once it has mostly risen."""
    if rise <= 0.0:
        return {}
    rect = layout.card_at(stage, rise)
    s = stage.s * (0.55 + 0.45 * min(1.0, rise))
    _card_shell(geo, rect, s, alpha * min(1.0, rise / 0.25))
    geo.flush()
    x0, y0, x1, y1 = rect
    cx = (x0 + x1) * 0.5
    a = alpha * max(0.0, min(1.0, (rise - 0.6) / 0.4))
    if a <= 0.0:
        return {}
    width = x1 - x0 - 48.0 * s

    y = y1 - 40.0 * s
    gfx.text_spaced(cx, y, texts.reveal_eyebrow(offer), 11.0 * s,
                    with_alpha(C.GOLD, a), 2.4 * s)
    shown = offer_mod.count_up(offer.amount, count_progress)
    big = 62.0 * s
    y -= big + 6.0 * s
    gfx.text_centered(cx, y, offer_mod.amount_text(offer, shown), big,
                      with_alpha(C.GOLD, a), shadow=True)
    y -= 28.0 * s
    gfx.text_centered(cx, y, gfx.fit(texts.reveal_subline(offer), 15.0 * s, width),
                      15.0 * s, with_alpha(C.TEXT, a))

    # Melt chip.
    y -= 34.0 * s
    melt = texts.melt_line(offer)
    chip_w = gfx.text_width(melt, 12.0 * s) + 26.0 * s
    chip = (cx - chip_w * 0.5, y - 8.0 * s, cx + chip_w * 0.5, y + 18.0 * s)
    geo.poly(rounded_rect_points(*chip, 13.0 * s), with_alpha((0.55, 0.75, 0.95, 0.14), a))
    geo.flush()
    gfx.text_centered(cx, y, melt, 12.0 * s, with_alpha((0.80, 0.90, 1.0, 1.0), a))

    # Today's prompt.
    lines = gfx.wrap(texts.prompt_text(offer, today), 15.0 * s, width - 24.0 * s, 2)
    box_h = 30.0 * s + 20.0 * s * len(lines)
    top = y - 18.0 * s
    prompt_box = (x0 + 24.0 * s, top - box_h, x1 - 24.0 * s, top)
    geo.poly(rounded_rect_points(*prompt_box, 10.0 * s),
             with_alpha((1.0, 1.0, 1.0, 0.045), a))
    geo.flush()
    ly = top - 20.0 * s
    gfx.text_centered(cx, ly, texts.prompt_label(), 10.0 * s, with_alpha(C.TEXT_MUTED, a))
    for line in lines:
        ly -= 20.0 * s
        gfx.text_centered(cx, ly, line, 15.0 * s, with_alpha(C.TEXT, a))

    labels = (texts.build_button(), texts.start_button())
    widths = (gfx.text_width(labels[0], 14.0 * s), gfx.text_width(labels[1], 14.0 * s))
    buttons = layout.card_buttons(rect, s, widths)
    _button(geo, buttons["primary"], labels[0], s, a, True, hover == "build")
    _button(geo, buttons["secondary"], labels[1], s, a, False, hover == "start")
    footer = texts.contest_line(offer, today) or texts.friend_footer(offer)
    if footer:
        gfx.text_centered(cx, y0 + 18.0 * s, gfx.fit(footer, 11.0 * s, width), 11.0 * s,
                          with_alpha(C.TEXT_MUTED, a))
    if rise < 0.98:
        return {}
    return {"build": buttons["primary"], "start": buttons["secondary"]}


def draw_error(geo: Geo, stage: layout.Stage, message: str, hover: Optional[str],
               alpha: float) -> Targets:
    s = stage.s
    x0, _y0, x1, _y1 = stage.card
    cw = x1 - x0
    ch = 210.0 * s
    cx = stage.ox
    top = stage.oy - 24.0 * s
    rect = (cx - cw * 0.5, max(12.0 * s, top - ch), cx + cw * 0.5, max(12.0 * s, top - ch) + ch)
    _card_shell(geo, rect, s, alpha)
    geo.flush()
    y = rect[3] - 44.0 * s
    gfx.text_centered(cx, y, texts.error_title(), 20.0 * s, with_alpha(C.TEXT, alpha))
    for line in gfx.wrap(texts.error_body(message), 13.0 * s, cw - 56.0 * s, 3):
        y -= 22.0 * s
        gfx.text_centered(cx, y, line, 13.0 * s, with_alpha(C.TEXT_MUTED, alpha))
    labels = (texts.retry_button(), texts.later_button())
    widths = (gfx.text_width(labels[0], 14.0 * s), gfx.text_width(labels[1], 14.0 * s))
    buttons = layout.card_buttons((rect[0], rect[1] - 16.0 * s, rect[2], rect[3]), s, widths)
    _button(geo, buttons["primary"], labels[0], s, alpha, True, hover == "retry")
    _button(geo, buttons["secondary"], labels[1], s, alpha, False, hover == "later")
    return {"retry": buttons["primary"], "later": buttons["secondary"]}
