# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Seasonal promotions — ``/api/v1/promotions``.

Two calls back the Build-mas present that opens after the splash:

* ``GET buildmas`` — whether this account has a present waiting: its kind
  (subscriber or gifted friend), amount, display label, expiry and whether it
  was already claimed. A 404 or any error means no offer: the screen fails
  closed and never shows.
* ``POST buildmas/claim`` — unwrap it. Idempotent on the backend: a second
  claim answers with the same grant. The client never grants credits itself.

Async only; the shared request queue delivers callbacks on the main thread.
"""

from typing import Callable, Optional

from ..constants import APIModule
from ..response import APIResponse
from .base_service import BaseService

BUILDMAS_OFFER = "buildmas"
BUILDMAS_CLAIM = "buildmas/claim"


class PromotionService(BaseService):
    """Client for the promotion endpoints the desktop app uses."""

    @property
    def module(self) -> APIModule:
        return APIModule.PROMOTIONS

    def buildmas_offer_async(
        self,
        *,
        on_success: Optional[Callable[[APIResponse], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        timeout: float = 15.0,
    ) -> str:
        return self.get_async(
            BUILDMAS_OFFER, timeout=timeout, on_success=on_success, on_error=on_error,
        )

    def buildmas_claim_async(
        self,
        *,
        on_success: Optional[Callable[[APIResponse], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        timeout: float = 20.0,
    ) -> str:
        return self.post_async(
            BUILDMAS_CLAIM, json={}, timeout=timeout,
            on_success=on_success, on_error=on_error,
        )


_instance: Optional[PromotionService] = None


def get_promotion_service() -> PromotionService:
    """Cached singleton."""
    global _instance
    if _instance is None:
        _instance = PromotionService()
    return _instance
