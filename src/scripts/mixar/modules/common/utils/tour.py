# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Whether the interactive onboarding tour currently owns the screen.

Autoshow, toasts, the update prompt and the Zen/Engine switch all defer
to a running tour; this is the one check they share. ``tour_pending`` covers
the moment before: scheduled, waiting for the splash or a settings import.
"""

import sys


def tour_running() -> bool:
    """True while the interactive onboarding tour owns the screen; a
    missing or half-loaded tour package reads as "not running"."""
    try:
        # A tour cannot be running before its session module loads. Importing
        # it just to ask pulls the overlay and GPU code into the splash timer.
        tour_session = sys.modules.get("mixar.modules.onboarding.core.tour.session")
        if tour_session is None:
            return False
        return bool(tour_session.is_running())
    except Exception:  # noqa: BLE001
        return False


def tour_pending() -> bool:
    """True while a tour is scheduled but has not started yet."""
    try:
        from mixar.modules.onboarding import core as onboarding
        return bool(onboarding.is_scheduled())
    except Exception:  # noqa: BLE001
        return False
