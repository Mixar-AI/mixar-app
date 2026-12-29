# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The game's own scripts: ES modules kept as text in the game document.

A script that an entity's ``script`` component names is that entity's
``Behaviour``. Every other script is global: the engine calls its default
export, ``(game) => void``, once before the game starts.

``check_source`` reads the source, it never runs it. It refuses what the play
host's policy blocks or the import map cannot resolve, so the author learns it
here and not from a blank page.
"""

from __future__ import annotations

import re

from ..constants import MAX_SCRIPT_BYTES, SCRIPT_NAME_PATTERN
from .schema import SOUNDS, is_asset_file

_FILE = re.compile(r"^script_([a-z][a-z0-9_]{0,39})\.js\Z")
_COMMENTS = re.compile(r"/\*.*?\*/|(?<![:\"'`\\])//[^\n]*", re.S)
_STATIC_IMPORT = re.compile(r"(?:^|[;\n}])\s*(?:import|export)\s*(?:[\w$*{][^;'\"`]*?\bfrom\s*)?(['\"])([^'\"\n]+)\1")
_DYNAMIC_IMPORT = re.compile(r"\bimport\s*\(")
_EVAL = re.compile(r"(?<![\w$.])eval\s*\(|\bnew\s+Function\s*\(")
_NETWORK = re.compile(r"\b(?:fetch|XMLHttpRequest|WebSocket|EventSource)\s*\(")
_TYPE = re.compile(r"\bstatic\s+type\s*=\s*['\"]([\w-]+)['\"]")
_ACTION = re.compile(r"\bregisterAction\s*\(\s*['\"]([\w-]+)['\"]")
# ``game.audio.play('boom.ogg')`` and ``.load('boom', 'boom.ogg')``: every argument on the line.
_AUDIO_CALL = re.compile(r"\baudio\s*(?:\?\s*)?\.\s*(?:play|load)\s*\(([^)\n]*)")
_LITERAL = re.compile(r"(['\"`])([^'\"`\n]{1,300})\1")
_DEFAULT_CLASS = re.compile(r"\bexport\s+default\s+class\b")


def valid_name(name) -> bool:
    return isinstance(name, str) and bool(re.match(SCRIPT_NAME_PATTERN, name)) and "\n" not in name


def file_name(name: str) -> str:
    return f"script_{name}.js"


def name_of(src) -> str | None:
    """``script_door.js``, ``./script_door.js`` or plain ``door`` -> ``door``."""
    text = str(src or "").removeprefix("./")
    match = _FILE.match(text)
    if match:
        return match.group(1)
    return text if valid_name(text) else None


def strip_comments(source: str) -> str:
    return _COMMENTS.sub(" ", source)


def check_source(source) -> tuple[list, list]:
    """``(errors, warnings)`` for one script."""
    if not isinstance(source, str) or not source.strip():
        return ["the source is empty"], []
    size = len(source.encode("utf-8", "replace"))
    if size > MAX_SCRIPT_BYTES:
        return [f"the source is {size // 1024} KB; the limit is {MAX_SCRIPT_BYTES // 1024} KB"], []
    code = strip_comments(source)
    errors, warnings = [], []
    for _quote, module in _STATIC_IMPORT.findall(code):
        if module != "mixar":
            errors.append(f"it imports '{module}': a game script imports only from 'mixar' "
                          "(three.js is its THREE export)")
    if _DYNAMIC_IMPORT.search(code):
        errors.append("it uses import(): a game script imports only from 'mixar', at the top")
    if _EVAL.search(code):
        errors.append("it uses eval or new Function, which the play page's policy blocks")
    if re.search(r"\brequire\s*\(", code):
        errors.append("it uses require(): scripts are ES modules, use import { ... } from 'mixar'")
    if _NETWORK.search(code):
        warnings.append("it opens a network connection: the play page allows its own files only")
    played = _asset_files(" ".join(_AUDIO_CALL.findall(code)))
    if played:
        errors.append(f"it plays the file {', '.join(played)}: a game has no sound files of its own, only the "
                      f"engine's sounds: {', '.join(SOUNDS)}")
    others = [name for name in _asset_files(code) if name not in played]
    if others:
        warnings.append(f"it names {', '.join(others)}: if that is a file, it is not in the game, which ships only its "
                        f"scene and the engine's own sounds ({', '.join(SOUNDS)})")
    if not re.search(r"\bexport\s+(?:default\b|\{[^}]*\bas\s+default\b)", code):
        errors.append("it has no default export: export default a Behaviour subclass (for an entity) or "
                      "a function (game) => { ... } (for the whole game)")
    return errors, warnings


def _asset_files(code: str) -> list:
    return list(dict.fromkeys(f"'{text}'" for _quote, text in _LITERAL.findall(code)
                              if " " not in text and is_asset_file(text)))


def registered_names(scripts: dict) -> tuple[set, set]:
    """Component types and action names the scripts themselves add."""
    types, actions = set(), set()
    for source in scripts.values():
        code = strip_comments(source if isinstance(source, str) else "")
        if "registerComponent" in code:
            types.update(_TYPE.findall(code))
        actions.update(_ACTION.findall(code))
    return types, actions


def is_behaviour(source: str) -> bool:
    """Its default export is a class, so it belongs on an entity."""
    return bool(_DEFAULT_CLASS.search(strip_comments(source or "")))


def entity_scripts(components: dict) -> list:
    """The ``files`` entries of an entity's ``script`` component."""
    script = (components or {}).get("script")
    files = script.get("files") if isinstance(script, dict) else None
    return [entry if isinstance(entry, dict) else {"src": entry} for entry in files or []]


def global_scripts(scripts: dict, entities: dict) -> list:
    """Names of the scripts no entity uses, in name order. ``entities``: id ->
    entity data. A class nobody uses is left out: it has nothing to run on."""
    used = {name_of(entry.get("src")) for data in entities.values()
            for entry in entity_scripts(data["components"])}
    return [name for name in sorted(scripts) if name not in used and not is_behaviour(scripts[name])]
