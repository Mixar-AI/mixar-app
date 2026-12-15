# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""When the present opens, and the two backend calls behind it.

``maybe_show`` runs from every successful sign-in (never for a guest). It asks
the backend for the offer; when one is waiting and this account has not seen
the present today, a timer opens it as soon as the user has left the splash.
The present goes before the onboarding tour: the tour asks ``blocks_tour``
and waits while the offer is loading (at most ``TOUR_WAIT_LIMIT_S``) or the
present is open.

Callbacks arrive on the main thread (the shared request queue delivers them
there). Every load carries a generation number, and logout bumps it, so a
late answer for one account never opens a present for the next.
"""

from __future__ import annotations

import datetime as dt
import os
import threading
import time
from typing import Callable, Optional

import bpy

from mixar.config.logging_config import get_logger

from .. import constants as C
from . import offer as offer_mod
from . import record

logger = get_logger(__name__)

_generation = 0
_identity = ""
_offer: Optional[offer_mod.Offer] = None
_preview = ""             # "", "1" (success) or "fail"
_pending_since = 0.0      # monotonic; 0 when no load or schedule is pending
_showing = False


def _today() -> dt.date:
    return dt.date.today()


def preview_mode() -> str:
    """The Dev-only preview switch, or ``""`` (always off outside Dev builds)."""
    value = os.environ.get(C.PREVIEW_ENV, "").strip().lower()
    if value not in ("1", "true", "fail"):
        return ""
    try:
        from mixar.config._build_env import DEV_BYPASS_ALLOWED
    except ImportError:
        return ""
    if not DEV_BYPASS_ALLOWED:
        return ""
    return "fail" if value == "fail" else "1"


def preview_offer() -> offer_mod.Offer:
    """A local stand-in offer for the Dev preview (never sent anywhere)."""
    expires = dt.datetime.combine(C.SHOW_UNTIL, dt.time(23, 59)).astimezone(
        dt.timezone.utc)
    return offer_mod.Offer(kind=C.KIND_SUBSCRIBER, amount=50, amount_label="$50",
                           expires_at=expires, claimed=False, gifter_name="",
                           prompt="")


def _record_path() -> str:
    try:
        return os.path.join(bpy.utils.user_resource('CONFIG'), "mixar", C.RECORD_FILE)
    except Exception:  # noqa: BLE001
        return ""


def current_offer() -> Optional[offer_mod.Offer]:
    return _offer


def is_preview() -> bool:
    return bool(_preview)


def is_showing() -> bool:
    return _showing


def set_showing(value: bool) -> None:
    global _showing, _pending_since
    _showing = bool(value)
    _pending_since = 0.0


def blocks_tour() -> bool:
    """True while the onboarding tour should wait for the present."""
    if _showing:
        return True
    return bool(_pending_since) and (time.monotonic() - _pending_since) < C.TOUR_WAIT_LIMIT_S


def mark_shown() -> None:
    """Remember today for this account, off the main thread."""
    path, identity, day = _record_path(), _identity, _today().isoformat()
    if not path or not identity:
        return
    threading.Thread(target=record.mark_shown, args=(path, identity, day),
                     name="buildmas-record", daemon=True).start()


def maybe_show(identity: str, is_guest: bool = False) -> bool:
    """Look for a present for *identity* and open it after the splash.

    Returns True when a load (or the Dev preview) was started.
    """
    global _generation, _identity, _offer, _preview, _pending_since
    if not identity or is_guest or _showing:
        return False
    if not offer_mod.in_window(_today()):
        return False
    _generation += 1
    token = _generation
    _identity = identity
    _offer = None
    _preview = preview_mode()
    _pending_since = time.monotonic()
    if _preview:
        _offer = preview_offer()
        logger.info("Build-mas: Dev preview (%s)", C.PREVIEW_ENV)
        _schedule_open(token)
        return True

    from mixar.modules.common.api.services import get_promotion_service

    def _on_success(response) -> None:
        global _offer, _pending_since
        if token != _generation:
            return
        parsed = offer_mod.parse_offer(offer_mod.unwrap(response))
        last = record.last_shown(_record_path(), identity)
        if not offer_mod.should_show(parsed, _today(), last):
            logger.info("Build-mas: no present to open (%s)",
                        "none" if parsed is None else
                        "claimed" if parsed.claimed else "seen today")
            _pending_since = 0.0
            return
        _offer = parsed
        _schedule_open(token)

    def _on_error(error) -> None:
        global _pending_since
        if token != _generation:
            return
        # 404 before the backend ships the offer, offline, 403 for a guest:
        # all mean "no present". Fail closed, quietly.
        logger.info("Build-mas: offer unavailable: %s", error)
        _pending_since = 0.0

    try:
        get_promotion_service().buildmas_offer_async(
            on_success=_on_success, on_error=_on_error)
    except Exception as exc:  # noqa: BLE001 — never break a sign-in
        logger.warning("Build-mas: offer request failed to start: %s", exc)
        _pending_since = 0.0
        return False
    return True


def open_preview(fail: bool = False) -> bool:
    """Dev builds: open the present now with a local offer (QA, design).

    Ignores the date window and the once-a-day record; the claim is local.
    """
    global _generation, _offer, _preview, _pending_since
    if _showing:
        return False
    _generation += 1
    _offer = preview_offer()
    _preview = "fail" if fail else "1"
    _pending_since = time.monotonic()
    _schedule_open(_generation)
    return True


def _operator_registered() -> bool:
    namespace, name = C.OP_GIFT.split(".", 1)
    return hasattr(getattr(bpy.ops, namespace, None), name)


def _schedule_open(token: int) -> None:
    def _fire():
        global _pending_since
        if token != _generation or _offer is None or _showing:
            return None
        try:
            from mixar.bootstrap import splash_menu
            if not splash_menu.onboarding_can_start():
                _pending_since = time.monotonic()  # still waiting on the user
                return 0.3
        except Exception:  # noqa: BLE001
            pass
        try:
            from mixar.modules.onboarding.core.tour import session as tour_session
            if tour_session.is_running():
                return 0.5   # Help ▸ Start tour got there first
        except Exception:  # noqa: BLE001
            pass
        if not _operator_registered():
            return 0.2
        try:
            namespace, name = C.OP_GIFT.split(".", 1)
            getattr(getattr(bpy.ops, namespace), name)('INVOKE_DEFAULT')
        except Exception as exc:  # noqa: BLE001
            logger.warning("Build-mas: %s invoke failed: %s", C.OP_GIFT, exc)
            _pending_since = 0.0
        return None

    try:
        bpy.app.timers.register(_fire, first_interval=0.2)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Build-mas: timer registration failed: %s", exc)


def claim(on_done: Callable[[bool, object], None]) -> None:
    """Unwrap the present: ``on_done(True, Offer)`` or ``on_done(False, msg)``.

    The Dev preview never calls the backend: it answers after a short delay.
    """
    token = _generation
    base = _offer
    if base is None:
        on_done(False, "")
        return
    if _preview:
        def _answer():
            if token == _generation:
                if _preview == "fail":
                    on_done(False, "")
                else:
                    on_done(True, base._replace(claimed=True))
            return None
        bpy.app.timers.register(_answer, first_interval=1.2)
        return

    from mixar.modules.common.api.services import get_promotion_service

    def _on_success(response) -> None:
        global _offer
        if token != _generation:
            return
        granted = offer_mod.apply_claim(base, offer_mod.unwrap(response))
        if granted is None:
            on_done(False, "")
            return
        _offer = granted
        try:
            from mixar.modules.common.usage.core import poller
            poller.request_refresh(force=True)
        except Exception:  # noqa: BLE001 — the balance catches up on its own
            pass
        on_done(True, granted)

    def _on_error(error) -> None:
        if token != _generation:
            return
        logger.warning("Build-mas: claim failed: %s", error)
        on_done(False, _error_message(error))

    get_promotion_service().buildmas_claim_async(
        on_success=_on_success, on_error=_on_error)


def _error_message(error) -> str:
    """The backend's own words for a 409/410/422 (e.g. "All gifts are
    claimed"), else ``""`` so the screen shows its friendly default."""
    status = getattr(error, "status_code", None)
    message = getattr(error, "message", "") or ""
    if status in (409, 410, 422) and message:
        try:
            from mixar.modules.common.job_queue.core.error_helpers import sanitize_message
            return sanitize_message(message, "")[:160]
        except Exception:  # noqa: BLE001
            return message[:160]
    return ""


def clear() -> None:
    """Logout: forget the offer and drop every answer still in flight."""
    global _generation, _identity, _offer, _preview, _pending_since
    _generation += 1
    _identity = ""
    _offer = None
    _preview = ""
    _pending_since = 0.0
