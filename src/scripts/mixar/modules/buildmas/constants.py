# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Constants for the Build-mas present (Christmas 2026 offer)."""

from __future__ import annotations

import datetime as _dt

from mixar.modules.common.i18n import n_

#: Operator that hosts the present screen (``ui/operators/gift_ops.py``).
OP_GIFT = "mixar.buildmas_gift"

#: Hard client-side window, in local dates. Outside it the app never asks
#: the backend and never shows the present, so a stale build cannot bring
#: Christmas back in July. The backend still decides who is eligible.
SHOW_FROM = _dt.date(2026, 12, 1)
SHOW_UNTIL = _dt.date(2026, 12, 31)

#: ``MIXAR_BUILDMAS_PREVIEW=1`` opens a local preview after the splash on a
#: Dev build only (``_build_env.DEV_BYPASS_ALLOWED``): it never calls the
#: backend and its "claim" is simulated. ``=fail`` previews the error path.
PREVIEW_ENV = "MIXAR_BUILDMAS_PREVIEW"

#: The present waits this long for the offer before the tour stops waiting.
TOUR_WAIT_LIMIT_S = 8.0

#: Local record of when each account last saw the present (per day).
RECORD_FILE = "buildmas.json"

#: Offer kinds the backend reports.
KIND_SUBSCRIBER = "subscriber"
KIND_FRIEND = "friend"

#: Screen phases, published on ``WindowManager.mixar_buildmas_phase``.
PHASE_IDLE = "IDLE"            # wrapped, waiting for clicks
PHASE_OPENING = "OPENING"      # claim in flight: the box rumbles
PHASE_BURST = "BURST"          # lid flies, confetti, amount counts up
PHASE_REVEAL = "REVEAL"        # card settled, buttons live
PHASE_ERROR = "ERROR"          # claim failed: retry or later
PHASE_CLOSED = "CLOSED"
PHASES = (PHASE_IDLE, PHASE_OPENING, PHASE_BURST, PHASE_REVEAL,
          PHASE_ERROR, PHASE_CLOSED)

#: Clicks (or Space/Return presses) it takes to tear the paper open.
CLICKS_TO_OPEN = 3

#: The rumble lasts at least this long, so a fast claim still feels earned.
MIN_RUMBLE_S = 0.9
#: Burst → card settled.
BURST_S = 1.6
#: Amount count-up after the lid flies.
COUNT_UP_S = 1.2

#: Frame interval while animating; the screen is short-lived and the only
#: region it tags is its host region.
FRAME_S = 1.0 / 60.0

#: Particle budgets.
SNOW_FLAKES = 90
CONFETTI_PIECES = 140

#: Palette: Mixar Forest plus the present's festive colours.
BACKDROP = (0.035, 0.045, 0.04, 0.90)
TEXT = (0.886, 0.886, 0.886, 1.0)          # #E2E2E2
TEXT_MUTED = (0.62, 0.66, 0.62, 1.0)
GOLD = (0.98, 0.78, 0.30, 1.0)
GOLD_DEEP = (0.80, 0.55, 0.14, 1.0)
PAPER = (0.78, 0.14, 0.17, 1.0)
PAPER_SHADE = (0.55, 0.07, 0.11, 1.0)
PAPER_LIGHT = (0.90, 0.26, 0.26, 1.0)
GREEN = (0.184, 0.349, 0.184, 1.0)         # #2F592F selected green
GREEN_HOVER = (0.27, 0.47, 0.25, 1.0)
FOCUS = (0.498, 0.608, 0.471, 1.0)         # #7F9B78
CARD = (0.075, 0.085, 0.08, 0.97)
CARD_EDGE = (0.30, 0.36, 0.29, 1.0)
CONFETTI_COLORS = (
    (0.98, 0.78, 0.30, 1.0), (0.85, 0.20, 0.22, 1.0), (0.30, 0.62, 0.32, 1.0),
    (0.95, 0.95, 0.92, 1.0), (0.50, 0.75, 0.95, 1.0),
)

#: One Build-mas prompt a day (Dec 17 – Dec 31), from the campaign plan.
#: Shown after unwrapping; "Build it" drops it into the Agent composer.
DAILY_PROMPTS = {
    (12, 17): n_("A snowball-fight arena"),
    (12, 18): n_("A sleigh race through a neon city"),
    (12, 19): n_("A cozy log cabin you can walk around"),
    (12, 20): n_("Santa's workshop: a toy-factory sim"),
    (12, 21): n_("A game set on the longest night of the year"),
    (12, 22): n_("Catch the presents before they hit the ground"),
    (12, 23): n_("Your hometown under snow"),
    (12, 24): n_("Deliver every present before sunrise"),
    (12, 25): n_("A game the whole family can play after dinner"),
    (12, 26): n_("Escape the mountain of wrapping paper"),
    (12, 27): n_("An ice-skating rhythm game"),
    (12, 28): n_("A gingerbread house builder"),
    (12, 29): n_("Reindeer kart racing"),
    (12, 30): n_("A world inside a snow globe"),
    (12, 31): n_("A game that ends with fireworks at midnight"),
}
#: Before Dec 17 (or a prompt-less day) the first prompt is offered.
DEFAULT_PROMPT = (12, 17)

#: Teasers that cycle under the wrapped box, one per click.
TEASERS = (
    n_("Click the present to unwrap it"),
    n_("Something rattled…"),
    n_("Almost! One more tug"),
)
