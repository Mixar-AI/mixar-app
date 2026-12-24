# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Background refresher for the account card's credit balance.

Follows the house handler pattern: a light repeating ``bpy.app.timers``
tick decides *whether* to fetch, a daemon thread does the HTTP call and
touches no ``bpy``, and the result is written back through the
main-thread inbox. The draw path never triggers work — it only
reads :mod:`.state`.

Refresh triggers, in order of how much they matter:

* the TTL tick (the balance must not go stale while the app sits open),
* login (a fresh account must not inherit the previous user's figures),
* queue drain (generations are what actually spend credits, so the
  number the user just watched change is refreshed as soon as it does).
"""

from __future__ import annotations

import threading
import time
from typing import Optional

import bpy

from mixar.config.logging_config import get_logger

from mixar.modules.common.utils.threads import submit_refresh
from mixar.modules.common import main_thread_inbox

from ..constants import (
    USAGE_INITIAL_DELAY_SECONDS,
    USAGE_MIN_FETCH_GAP_SECONDS,
    USAGE_REQUEST_TIMEOUT_SECONDS,
)
from . import account, state

logger = get_logger(__name__)

#: How often the supervising timer wakes to re-evaluate staleness. Cheap
#: relative to the TTL, so a login-triggered refresh lands promptly.
_TICK_SECONDS = 5.0

_timer_registered = False
_epoch = 0
_fetch_in_flight = False
_last_fetch_started = 0.0
_force_next = False
_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Redraw
# ---------------------------------------------------------------------------


def _tag_topbar_redraw() -> None:
    """Repaint the top bar so an open account card picks up new figures.

    The top bar lives in ``Window.global_areas``, not ``screen.areas`` —
    tagging only the latter leaves a card that is open during a refresh
    showing the previous numbers until the pointer moves.
    """
    try:
        for window in bpy.context.window_manager.windows:
            for area in getattr(window, "global_areas", []) or []:
                if area.type in {'TOPBAR', 'STATUSBAR'}:
                    area.tag_redraw()
            screen = getattr(window, "screen", None)
            if screen is None:
                continue
            for area in screen.areas:
                if area.type == 'TOPBAR':
                    area.tag_redraw()
    except Exception as exc:  # noqa: BLE001 — redraw is best-effort
        logger.debug("usage meter: redraw tag failed: %s", exc)


# ---------------------------------------------------------------------------
# Fetch
# ---------------------------------------------------------------------------


def _mirror_to_rna(snapshot: state.UsageSnapshot) -> None:
    """Project the snapshot onto WindowManager properties.

    The profile card is drawn in C++ and cannot reach this module's
    cache, so RNA is the only channel. Main thread only.
    """
    try:
        wm = bpy.context.window_manager
    except Exception:  # noqa: BLE001 — no window manager during shutdown
        return

    try:
        wm.mixar_usage_ready = snapshot.fetched_at > 0.0
        wm.mixar_usage_has_subscription = snapshot.has_subscription
        wm.mixar_usage_plan_name = snapshot.plan_name
        wm.mixar_usage_credits_remaining = snapshot.credits_remaining
        wm.mixar_usage_monthly_remaining = snapshot.monthly_remaining
        wm.mixar_usage_bonus_remaining = snapshot.bonus_remaining
        wm.mixar_usage_has_allowance = snapshot.has_allowance
        wm.mixar_usage_can_top_up = snapshot.can_top_up
        wm.mixar_usage_stale = bool(snapshot.error)
        # Last, so an odd gift value can never cost the figures above.
        wm.mixar_usage_gift_remaining = snapshot.gift_remaining
        wm.mixar_usage_gift_expires = snapshot.gift_expires
    except AttributeError:
        # Properties not registered yet (UI auto-discovery is time-budgeted
        # and can lag the first fetch); the next refresh mirrors them.
        pass
    except Exception as exc:  # noqa: BLE001
        logger.debug("usage meter: RNA mirror failed: %s", exc)


def _refresh_agent_models_on_tier_change(previous: state.UsageSnapshot,
                                         current: state.UsageSnapshot) -> None:
    """Revalidate the agent models catalog after a plan change.

    ``eligible`` in that catalog is derived from the caller's tier, so an
    upgrade or downgrade changes which models the picker may offer without
    anything else noticing. `state.tier_changed` holds the (pure) rule; the call
    lives here because the poller is the module that already owns bpy and the
    main thread.
    """
    if not state.tier_changed(previous, current):
        return
    try:
        from mixar.modules.byok.core import models_cache

        models_cache.refresh()
    except Exception as exc:  # noqa: BLE001 — never break the meter
        logger.debug("usage meter: agent models refresh failed: %s", exc)


def _notify_low_credit(previous: state.UsageSnapshot,
                      current: state.UsageSnapshot) -> None:
    """A live drop to the low-credit threshold offers Refer a Friend in a
    toast; the rule lives with the dialog it points at."""
    try:
        from mixar.modules.referrals.core import low_credit

        low_credit.notify_if_crossed(previous, current)
    except Exception as exc:  # noqa: BLE001 — never break the meter
        logger.debug("usage meter: low-credit toast failed: %s", exc)


def _apply_snapshot(snapshot: state.UsageSnapshot) -> None:
    """Main-thread write-back."""
    previous = state.get_snapshot()
    state.set_snapshot(snapshot)
    _mirror_to_rna(snapshot)
    _tag_topbar_redraw()
    _refresh_agent_models_on_tier_change(previous, snapshot)
    _notify_low_credit(previous, snapshot)


def _schedule_apply(snapshot, epoch):
    def apply():
        if _timer_registered and epoch == _epoch and _is_logged_in():
            _apply_snapshot(snapshot)

    main_thread_inbox.post(apply)


def _fetch_worker(epoch) -> None:
    """Daemon-thread body: one status fetch, no ``bpy`` access."""
    global _fetch_in_flight

    try:
        from mixar.modules.common.api.services import get_subscription_service

        response = get_subscription_service().get_status(
            timeout=USAGE_REQUEST_TIMEOUT_SECONDS
        )

        if response.status_code == 404:
            # Free tier / no subscription payment on record. A normal
            # account state — surface it as such, not as an error.
            snapshot = state.snapshot_free_tier()
        elif response.success:
            snapshot = state.snapshot_from_payload(response.data)
        else:
            snapshot = state.snapshot_error(
                response.message or "HTTP %s" % response.status_code
            )
    except Exception as exc:  # noqa: BLE001 — offline / auth / parse
        snapshot = state.snapshot_error(str(exc))
        logger.debug("usage meter: fetch failed: %s", exc)

    _schedule_apply(snapshot, epoch)
    with _lock:
        if epoch == _epoch:
            _fetch_in_flight = False


def _start_fetch() -> None:
    """Kick the worker thread if one is not already running."""
    global _fetch_in_flight, _last_fetch_started, _force_next

    with _lock:
        if _fetch_in_flight:
            return
        _fetch_in_flight = True
        _last_fetch_started = time.monotonic()
        _force_next = False

    if submit_refresh(_fetch_worker, _epoch) is None:
        with _lock:
            _fetch_in_flight = False
            _last_fetch_started = 0.0
            _force_next = True


# ---------------------------------------------------------------------------
# Timer
# ---------------------------------------------------------------------------


def _is_logged_in() -> bool:
    """A signed-in ACCOUNT: a guest has no wallet and the status route
    answers it 403, so the meter stays empty until the sign-in."""
    try:
        wm = bpy.context.window_manager
        return bool(getattr(wm, "mixie_chat_is_logged_in", False)) and not bool(
            getattr(wm, "mixie_chat_is_guest", False)
        )
    except Exception:  # noqa: BLE001 — no window manager yet
        return False


def _should_fetch() -> bool:
    """Whether this tick warrants a network call."""
    with _lock:
        if _fetch_in_flight:
            return False
        forced = _force_next
        since_last = time.monotonic() - _last_fetch_started

    if _last_fetch_started > 0.0 and since_last < USAGE_MIN_FETCH_GAP_SECONDS:
        # Rate floor applies to forced refreshes too — a burst of finished
        # jobs must not become a burst of status calls.
        return False

    return forced or state.is_stale()


def _tick() -> Optional[float]:
    """Repeating timer body. Returns the next interval, never None so the
    timer survives a logged-out stretch and resumes after login."""
    try:
        if not _is_logged_in():
            # Logged out: make sure a previous user's figures are gone —
            # from the cache, from RNA, and from the greeting.
            if state.get_snapshot() is not state.EMPTY:
                state.clear()
                _mirror_to_rna(state.EMPTY)
                account.clear()
                _tag_topbar_redraw()
            return _TICK_SECONDS

        if _should_fetch():
            _start_fetch()
    except Exception as exc:  # noqa: BLE001 — a timer must never die
        logger.debug("usage meter: tick failed: %s", exc)

    return _TICK_SECONDS


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def request_refresh(force: bool = True) -> None:
    """Ask for a refresh on the next tick.

    Safe to call from any thread and from operator/notification callbacks.
    ``force`` bypasses the TTL but never the rate floor.
    """
    global _force_next
    with _lock:
        _force_next = _force_next or force


def on_logout() -> None:
    """Drop the cached figures so the card blanks immediately."""
    _invalidate()
    state.clear()
    _mirror_to_rna(state.EMPTY)
    account.clear()
    _tag_topbar_redraw()


def start() -> None:
    """Register the supervising timer (idempotent)."""
    global _timer_registered
    if _timer_registered:
        return
    try:
        bpy.app.timers.register(
            _tick,
            first_interval=USAGE_INITIAL_DELAY_SECONDS,
            persistent=True,
        )
        _timer_registered = True
        logger.info("Usage meter poller started")
    except Exception as exc:  # noqa: BLE001
        logger.warning("usage meter: timer registration failed: %s", exc)


def _invalidate():
    global _epoch, _fetch_in_flight, _last_fetch_started
    with _lock:
        _epoch += 1
        _fetch_in_flight = False
        _last_fetch_started = 0.0


def stop() -> None:
    """Unregister the supervising timer (idempotent)."""
    global _timer_registered
    try:
        if bpy.app.timers.is_registered(_tick):
            bpy.app.timers.unregister(_tick)
    except Exception:  # noqa: BLE001 — already gone
        pass
    _timer_registered = False
    _invalidate()
