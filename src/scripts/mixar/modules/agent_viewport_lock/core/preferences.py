# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Persisted on/off preference for the agent viewport lock."""

from mixar.config.config import add_config, get_config

_CONFIG_KEY = "agent_viewport_lock"


def is_enabled() -> bool:
    """On unless the user has explicitly turned it off. Never raises: it is
    read from draw callbacks and the input modal."""
    try:
        return bool(get_config().get(_CONFIG_KEY, True))
    except Exception:
        return True


def set_enabled(enabled: bool) -> bool:
    return add_config(_CONFIG_KEY, bool(enabled))
