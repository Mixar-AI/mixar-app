# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Christmas theme switch: when it is on by default, and the user's choice.

The theme (snow over the Agent island, a Santa hat on its status pill) turns
itself on during the holiday season, 1 December to 6 January. A user who
switches it either way keeps that choice for the rest of the season it was
made in; the next season starts from the default again, so an "off" in one
December does not silence every later one, and an "on" in July does not snow
forever.

Bpy-free so the rule is testable outside Blender. Persisted through the
per-user config overlay (``add_config``), never the bundled config.
"""

from __future__ import annotations

import datetime

CONFIG_KEY = "christmas_theme_choice"

SEASON_START = (12, 1)   # month, day (inclusive)
SEASON_END = (1, 6)      # month, day (inclusive), in the following year


def in_season(today: datetime.date) -> bool:
    """True from 1 December through 6 January."""
    md = (today.month, today.day)
    return md >= SEASON_START or md <= SEASON_END


def season_id(today: datetime.date) -> int:
    """The year whose December a date belongs to, split at midsummer.

    January 2027 belongs to the 2026 season; anything from July on belongs to
    the coming December's.
    """
    return today.year if today.month >= 7 else today.year - 1


def resolve(choice, today: datetime.date) -> bool:
    """Whether the theme is on, given a stored choice (or None) and a date."""
    if isinstance(choice, dict) and choice.get("season") == season_id(today):
        enabled = choice.get("enabled")
        if isinstance(enabled, bool):
            return enabled
    return in_season(today)


def make_choice(enabled: bool, today: datetime.date) -> dict:
    return {"season": season_id(today), "enabled": bool(enabled)}


def load_enabled(today: datetime.date | None = None) -> bool:
    from mixar.config.config import get_config
    today = today or datetime.date.today()
    try:
        choice = get_config().get(CONFIG_KEY)
    except Exception:
        choice = None
    return resolve(choice, today)


def save_enabled(enabled: bool, today: datetime.date | None = None) -> bool:
    from mixar.config.config import add_config
    today = today or datetime.date.today()
    return add_config(CONFIG_KEY, make_choice(enabled, today))
