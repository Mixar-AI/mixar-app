# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""When each account on this device last saw the present (no ``bpy``).

``<config>/mixar/buildmas.json`` maps a hash of the account email to the ISO
date the present last opened, so "Later" does not nag again the same day and
the next account on a shared machine still gets its own. Accounts are stored
hashed: the file never holds an address. Reads and writes are a few hundred
bytes; failures are swallowed (worst case the present shows once more).
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Dict

_MAX_ENTRIES = 32


def account_key(identity: str) -> str:
    return hashlib.sha256((identity or "").strip().lower().encode("utf-8")).hexdigest()[:20]


def _load(path: str) -> Dict[str, str]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}


def last_shown(path: str, identity: str) -> str:
    """The ISO date this account last saw the present, or ``""``."""
    if not path or not identity:
        return ""
    return _load(path).get(account_key(identity), "")


def mark_shown(path: str, identity: str, day: str) -> bool:
    """Record that this account saw the present on *day*. True on success."""
    if not path or not identity:
        return False
    data = _load(path)
    data[account_key(identity)] = day
    if len(data) > _MAX_ENTRIES:
        # Keep the most recent dates; ISO dates sort chronologically.
        data = dict(sorted(data.items(), key=lambda kv: kv[1])[-_MAX_ENTRIES:])
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
