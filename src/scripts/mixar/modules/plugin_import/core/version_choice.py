# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Blender versions whose keymaps and theme can be imported.

Listed once on a worker thread, because the panel draws from it and a draw
must not read the disk (a home folder can be on a slow network drive).
"""

from __future__ import annotations

import threading

from .discovery import find_preference_versions

NONE = "NONE"

# Blender keeps pointers into these strings, so the list must stay alive.
_items: list[tuple[str, str, str]] = [(NONE, "-", "")]
_started = False


def items(_self=None, _context=None) -> list[tuple[str, str, str]]:
    """Enum items, newest version first; one ``NONE`` item until known."""
    return _items


def available() -> list[str]:
    return [identifier for identifier, _label, _tip in _items if identifier != NONE]


def list_now() -> list[str]:
    """Read the versions from disk, on any thread but the main one."""
    global _items, _started
    _started = True
    found = [version for version, _path in find_preference_versions()]
    if found:
        _items = [(version, f"Blender {version}", "") for version in found]
    return found


def ensure_listed(on_listed) -> None:
    """List the versions in the background, once per session. ``on_listed``
    runs on the worker thread."""
    global _started
    if _started:
        return
    _started = True

    def work():
        if list_now():
            on_listed()

    threading.Thread(target=work, name="mixar-blender-versions", daemon=True).start()
