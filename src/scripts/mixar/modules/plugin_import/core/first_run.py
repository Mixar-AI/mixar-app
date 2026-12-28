# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What the first-launch splash can offer from earlier Blender versions.

The splash draws once and then sits still, so the answer has to be there for
its first draw. The disk is read on a worker thread and that draw waits for it
only briefly: on a slow drive the splash opens without the offer, and the same
import stays available in Preferences.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from mixar.config.logging_config import get_logger

from . import version_choice
from .source_select import scan_sources

logger = get_logger(__name__)

FIRST_DRAW_WAIT_S = 0.1


@dataclass(frozen=True)
class Offer:
    versions: tuple[str, ...]       # versions with something to bring, newest first
    addons: int
    preferences: tuple[str, ...]    # versions with saved keymaps and theme


_offer: Offer | None = None
_thread: threading.Thread | None = None


def _look() -> None:
    global _offer
    try:
        scan = scan_sources()
        if scan is None:
            return
        preferences = version_choice.list_now()
        useful = {*scan.plugin_versions, *preferences}
        if useful:
            _offer = Offer(tuple(v for v in scan.versions if v in useful),
                           len(scan.plugins), tuple(preferences))
    except Exception:  # noqa: BLE001 - no offer is fine, a broken first launch is not
        logger.exception("Looking for earlier Blender versions failed")


def offer() -> Offer | None:
    """What can be imported, or ``None``. Looks once per session."""
    global _thread
    if _thread is None:
        _thread = threading.Thread(target=_look, name="mixar-first-run-import", daemon=True)
        _thread.start()
        _thread.join(FIRST_DRAW_WAIT_S)
    return _offer


def chosen_parts(state) -> dict[str, bool]:
    """The ticked parts that exist, as ``SettingsImport`` arguments."""
    found = offer()
    preferences = bool(found and found.preferences)
    return {
        "addons": bool(found and found.addons and state.import_addons),
        "keymaps": preferences and state.import_keymaps,
        "theme": preferences and state.import_theme,
    }
