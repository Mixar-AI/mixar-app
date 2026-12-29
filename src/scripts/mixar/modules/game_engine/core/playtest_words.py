# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What a playtest says, without where this computer keeps things.

A browser that will not start names its profile folder, and with it the user.
The agent gets the sentence without the place: ``Failed to create (a file on
this computer): File exists``. The page's own words stay readable: addresses of
the local preview are kept, and a path inside the game (``/scripts/car.js``)
keeps its file name. No ``bpy``.
"""

from __future__ import annotations

import getpass
import os
import re
import tempfile
from typing import Any, Dict, List
from urllib.parse import unquote

A_FILE = "(a file on this computer)"
_HOME = "/Users/_"  # stands in for a known folder until its whole path is taken out

# First folders of a computer, not of a game's web address.
_ROOTS = frozenset((
    "applications", "bin", "cores", "dev", "etc", "home", "lib", "library", "media", "mnt", "opt", "private", "proc",
    "root", "run", "sbin", "snap", "srv", "sys", "system", "tmp", "users", "usr", "var", "volumes"))
# Account names that name nobody, and that are ordinary words.
_ANYONE = frozenset(("admin", "administrator", "game", "guest", "root", "test", "user"))

# A folder may have spaces in its name, as a slash still follows; the last part ends at one.
_FOLDER = r"""(?:[^/\\\n"'<>|:]|'(?=\w))+[/\\]+"""
_LAST = r"""[^\s/\\"'<>|:,;)\]]*"""
_PLACE = re.compile(
    r"""(?P<url>https?://[^\s"'<>]+)"""
    rf"""|(?P<local>file:/+(?:{_FOLDER})*{_LAST}|\b[A-Za-z]:[/\\]+(?:{_FOLDER})*{_LAST}|\\\\(?:{_FOLDER})*{_LAST})"""
    rf"""|(?P<path>~?(?<![\w/])/(?=[^\s/])(?:{_FOLDER})*{_LAST})""")


def _names() -> List[str]:
    """The user's account name, as the system and as the home folder have it."""
    names = {os.path.basename(os.path.expanduser("~").rstrip("/\\"))}
    try:
        names.add(getpass.getuser())
    except Exception:  # noqa: BLE001 - no such account, or no password database
        pass
    return [name for name in names if len(name) > 2 and name.lower() not in _ANYONE]


def _folders() -> List[str]:
    """The home and temporary folders however they may be written, longest first."""
    found = set()
    for folder in (os.path.expanduser("~"), tempfile.gettempdir()):
        for path in (folder, os.path.realpath(folder)):
            path = path.rstrip("/\\")
            if len(path) > 3:
                found |= {path, path.replace("\\", "/"), path.replace("\\", "\\\\")}
    return sorted(found, key=len, reverse=True)


def without_places(text: str) -> str:
    """``text`` with no local path and no account name in it."""
    text = str(text)
    for folder in _folders():
        text = re.sub(re.escape(folder) + r"(?![\w.-])", lambda _found: _HOME, text, flags=re.I)
    names = _names()

    def named(part: str) -> bool:
        return any(name.lower() in part.lower() for name in names)

    def replace(found: re.Match) -> str:
        whole = found.group()
        if found.lastgroup == "url":
            plain = unquote(whole)
            return A_FILE if _HOME in plain or named(plain) else whole
        parts = [part for part in re.split(r"[/\\]+", whole) if part]
        if found.lastgroup == "local" or parts[0] == "~" or parts[0].lower() in _ROOTS or named(whole):
            return A_FILE
        return parts[-1] if len(parts) > 1 else whole

    text = _PLACE.sub(replace, text)
    for name in names:
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "(the user)", text, flags=re.I)
    return text


def clean_result(result: Dict[str, Any]) -> None:
    """The errors and warnings of a playtest's result, in place, and the summary that repeats them."""
    for key in ("warnings", "summary"):
        result[key] = [without_places(text) for text in result.get(key) or []]
    result["errors"] = [
        {key: without_places(value) if isinstance(value, str) else value for key, value in error.items()}
        if isinstance(error, dict) else without_places(error) for error in result.get("errors") or []]
