# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Every string the present screen draws, translated at display time.

Templates use named placeholders (``{name}``, ``{amount}``) and are translated
before formatting. Server text (the amount label, a gifter's name, a server
error) is inserted as data, never translated. Copy follows the campaign plan.
"""

from __future__ import annotations

import datetime as dt
from typing import Optional

from mixar.modules.common.i18n import iface_

from .. import constants as C
from . import offer as offer_mod

#: The contest closes at the end of this day (local).
CONTEST_LAST_DAY = dt.date(2026, 12, 23)


def eyebrow(offer: offer_mod.Offer) -> str:
    return iface_("15 DAYS OF BUILD-MAS")


def headline(offer: offer_mod.Offer) -> str:
    if offer.kind == C.KIND_FRIEND:
        if offer.gifter_name:
            return iface_("{name} got you a Christmas present").format(name=offer.gifter_name)
        return iface_("Someone got you a Christmas present")
    return iface_("Santa left something in your Mixar account")


def teaser(clicks: int, opening: bool) -> str:
    if opening:
        return iface_("Tearing the paper…")
    return iface_(C.TEASERS[min(max(0, clicks), len(C.TEASERS) - 1)])


def keys_hint() -> str:
    return iface_("Click, or press Space")


def tag_label() -> str:
    return iface_("For you")


def not_now() -> str:
    return iface_("Not now")


def reveal_eyebrow(offer: offer_mod.Offer) -> str:
    if offer.kind == C.KIND_FRIEND:
        return iface_("MERRY CHRISTMAS")
    return iface_("YOU UNWRAPPED")


def reveal_subline(offer: offer_mod.Offer) -> str:
    if offer.kind == C.KIND_FRIEND:
        return iface_("in AI credits to build your first game, no card needed")
    return iface_("in AI credits, used before your plan credits")


def melt_line(offer: offer_mod.Offer, now: Optional[dt.datetime] = None) -> str:
    now = now or dt.datetime.now(dt.timezone.utc)
    left = offer_mod.countdown(offer.expires_at, now)
    if left is None:
        return iface_("Melts at midnight on New Year's Eve")
    days, hours, minutes = left
    if days:
        return iface_("Melts in {days}d {hours}h {minutes}m, on New Year's Eve").format(
            days=days, hours=hours, minutes=minutes)
    return iface_("Melts in {hours}h {minutes}m. One last build?").format(
        hours=hours, minutes=minutes)


def prompt_label() -> str:
    return iface_("TODAY'S BUILD-MAS PROMPT")


def prompt_text(offer: offer_mod.Offer, today: dt.date) -> str:
    """The server's prompt of the day (shown as sent), else the plan's."""
    if offer.prompt:
        return offer.prompt
    return iface_(C.DAILY_PROMPTS[offer_mod.prompt_key(today)])


def prompt_for_agent(offer: offer_mod.Offer, today: dt.date) -> str:
    """What "Build it" puts in the composer: untranslated, like all agent text."""
    idea = offer.prompt or C.DAILY_PROMPTS[offer_mod.prompt_key(today)]
    return f"Build-mas: make me a game. {idea}."


def build_button() -> str:
    return iface_("Build it with Mixie")


def start_button() -> str:
    return iface_("Start building")


def contest_line(offer: offer_mod.Offer, today: dt.date) -> str:
    if offer.kind != C.KIND_SUBSCRIBER or today > CONTEST_LAST_DAY:
        return ""
    return iface_("Post your build with #BuildMas by Dec 23 for a shot at $100 more")


def friend_footer(offer: offer_mod.Offer) -> str:
    if offer.kind != C.KIND_FRIEND:
        return ""
    return iface_("Describe a game in one sentence and Mixie builds it with you")


def error_title() -> str:
    return iface_("The elves dropped it")


def error_body(server_text: str) -> str:
    return server_text or iface_(
        "We couldn't unwrap your present. Check your connection and try again.")


def retry_button() -> str:
    return iface_("Try again")


def later_button() -> str:
    return iface_("Later")
