# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Who owns an Escape press in the Agent chat while Sketch is armed.

The Agent Chat region keymap binds Escape to ``mixie_chat.abort_session``,
and region keymaps run before the Window keymap that holds
``mixar.scribble_done``. Abort polls True in IDLE whenever the scene has a
session id, so without this check Escape over the island's transcript after
any chat turn cancelled the session (and reopened its sent marks) instead of
canceling the active Feedback edit.
"""

from __future__ import annotations


def escape_belongs_to_sketch(context, event) -> bool:
    """True for an Escape press while Sketch is armed: abort steps aside."""
    if getattr(event, "type", None) != "ESC" or getattr(event, "value", None) != "PRESS":
        return False
    wm = getattr(context, "window_manager", None)
    if wm is None:
        return False
    try:
        from mixar.modules.scribble_mark.core import scribble_mode
        return bool(scribble_mode.is_armed(wm))
    except Exception:  # noqa: BLE001 — never block Stop on a Sketch lookup
        return False
