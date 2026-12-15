# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pure helpers for the Build-mas present (no ``bpy``, unit-tested).

The backend owns the offer: who is eligible, how much, when it melts and
whether it was claimed. Parsing fails closed: anything missing or malformed
reads as "no offer", so the screen never shows a present it cannot deliver.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Dict, NamedTuple, Optional, Tuple

from .. import constants as C


class Offer(NamedTuple):
    kind: str                    # C.KIND_SUBSCRIBER or C.KIND_FRIEND
    amount: int                  # whole units, for the count-up
    amount_label: str            # server-formatted, e.g. "$50"
    expires_at: Optional[dt.datetime]
    claimed: bool
    gifter_name: str             # friend offers only; may be empty
    prompt: str                  # server's prompt of the day; may be empty


def unwrap(response: Any) -> Dict[str, Any]:
    """The ``data`` payload of a ``{status, data}`` envelope, or ``{}``."""
    envelope = getattr(response, "data", None) or {}
    if not isinstance(envelope, dict):
        return {}
    data = envelope.get("data", envelope)
    return data if isinstance(data, dict) else {}


def parse_time(value: Any) -> Optional[dt.datetime]:
    """An ISO-8601 instant as an aware UTC datetime, or None."""
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        stamp = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.astimezone(dt.timezone.utc)


def _int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def label_for(amount: int, label: Any) -> str:
    """The server's label, else ``$<amount>``."""
    if isinstance(label, str) and label.strip():
        return label.strip()
    return f"${amount:,}"


def parse_offer(payload: Dict[str, Any]) -> Optional[Offer]:
    """An ``Offer`` from the ``GET buildmas`` payload, or None for no offer.

    Required: ``active`` and ``eligible`` true, a known ``kind`` and a
    positive ``amount``. ``claimed`` offers still parse (the caller skips
    them) so a claim that already happened elsewhere is recognised.
    """
    if not isinstance(payload, dict):
        return None
    if payload.get("active") is not True or payload.get("eligible") is not True:
        return None
    kind = payload.get("kind")
    if kind not in (C.KIND_SUBSCRIBER, C.KIND_FRIEND):
        return None
    amount = _int(payload.get("amount"))
    if amount <= 0:
        return None
    gifter = payload.get("gifter_name")
    prompt = payload.get("daily_prompt")
    return Offer(
        kind=kind,
        amount=amount,
        amount_label=label_for(amount, payload.get("amount_label")),
        expires_at=parse_time(payload.get("expires_at")),
        claimed=payload.get("claimed") is True,
        gifter_name=gifter.strip()[:40] if isinstance(gifter, str) else "",
        prompt=prompt.strip()[:120] if isinstance(prompt, str) else "",
    )


def apply_claim(offer: Offer, payload: Dict[str, Any]) -> Optional[Offer]:
    """The offer as the claim answered it, or None when it did not grant.

    The reveal shows what the backend granted, never what the client
    expected: a claim that answers a different amount shows that amount.
    """
    if not isinstance(payload, dict) or payload.get("claimed") is not True:
        return None
    granted = _int(payload.get("amount"))
    if granted:
        amount, label = granted, label_for(granted, payload.get("amount_label"))
    else:
        amount, label = offer.amount, offer.amount_label
    expires = parse_time(payload.get("expires_at")) or offer.expires_at
    return offer._replace(amount=amount, amount_label=label,
                          expires_at=expires, claimed=True)


def in_window(today: dt.date) -> bool:
    """True on the local dates the present may show at all."""
    return C.SHOW_FROM <= today <= C.SHOW_UNTIL


def should_show(offer: Optional[Offer], today: dt.date, last_shown: str,
                now: Optional[dt.datetime] = None) -> bool:
    """Open the present after the splash?

    Once a day per account (``last_shown`` is the ISO date it last opened),
    never once claimed or melted, never outside the client window.
    """
    if offer is None or offer.claimed or not in_window(today):
        return False
    if last_shown == today.isoformat():
        return False
    if offer.expires_at is not None:
        now = now or dt.datetime.now(dt.timezone.utc)
        if offer.expires_at <= now:
            return False
    return True


def countdown(expires_at: Optional[dt.datetime],
              now: dt.datetime) -> Optional[Tuple[int, int, int]]:
    """``(days, hours, minutes)`` left, or None when unknown or past."""
    if expires_at is None:
        return None
    seconds = int((expires_at - now).total_seconds())
    if seconds <= 0:
        return None
    minutes_total = seconds // 60
    days, rem = divmod(minutes_total, 24 * 60)
    hours, minutes = divmod(rem, 60)
    return days, hours, minutes


def prompt_key(today: dt.date) -> Tuple[int, int]:
    """Key into ``C.DAILY_PROMPTS`` for *today*; Dec 17's before launch."""
    key = (today.month, today.day)
    return key if key in C.DAILY_PROMPTS else C.DEFAULT_PROMPT


def count_up(amount: int, progress: float) -> int:
    """The amount shown ``progress`` (0..1) through the count-up; eases out."""
    p = max(0.0, min(1.0, progress))
    eased = 1.0 - (1.0 - p) ** 3
    return int(round(amount * eased))


def amount_text(offer: Offer, shown: int) -> str:
    """The label while counting: ``$37`` on the way to ``$50``.

    Server labels that are not ``<symbol><number>`` (e.g. "5,000 credits")
    show whole, without a count-up.
    """
    label = offer.amount_label
    digits = f"{offer.amount:,}"
    if label.endswith(digits) and not label[: -len(digits)].strip().isdigit():
        return label[: -len(digits)] + f"{shown:,}"
    return label
