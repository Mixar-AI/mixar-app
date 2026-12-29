# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The game document: ``scene["mixar_game"]``, a JSON string.

Only what somebody set is stored; ``read_document`` lays it over the defaults,
so deleting a key (``null`` in a patch) brings the default back. The runtime
fills every deeper default itself (``core/manifest.js``).

``scripts`` (``{ name: source }``) and ``publish`` (the published game's
record) live in the document too, but have their own functions: the agent's
``configure_game`` may not touch them.
"""

from __future__ import annotations

import copy
import json
import math

from ..constants import DATA_KEY

DEFAULTS = {
    "title": "",
    "description": "",
    "settings": {},
    "camera": {},
    "input": {"actions": {}},
    "rules": {"mode": "free"},
    "hud": {},
    "screens": {"title": True, "pause": True},
    "theme": {},
    "player": None,  # automatic; a name; False: a game with no player body
    "scripts": {},
    "publish": {},
}
OBJECT_KEYS = ("settings", "camera", "input", "rules", "hud", "screens", "theme",
               "scripts", "publish")
MANAGED_KEYS = ("scripts", "publish")


def merge_patch(target, patch):
    """RFC 7396 JSON merge patch; returns a new value, never edits ``target``."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    result = copy.deepcopy(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        key = str(key)
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge_patch(result.get(key), value)
    return result


def json_safe(value):
    """``value`` as plain JSON types: numpy scalars and arrays, tuples and sets
    become numbers and lists; a number that is not finite becomes None."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [json_safe(v) for v in value]
    if type(value).__module__ == "mathutils":  # Vector, Euler, Quaternion, Matrix rows
        return [json_safe(v) for v in value]
    for method in ("tolist", "to_dict", "to_list"):  # numpy; Blender ID property groups
        convert = getattr(value, method, None)
        if callable(convert) and type(value).__module__.split(".")[0] in ("numpy", "builtins", "idprop"):
            return json_safe(convert())
    return str(value)


def parse(raw) -> dict:
    """The stored JSON as a dict; anything unreadable is an empty document."""
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def with_defaults(stored: dict) -> dict:
    document = copy.deepcopy(DEFAULTS)
    for key, value in (stored or {}).items():
        if key in OBJECT_KEYS:
            if isinstance(value, dict):
                document[key] = {**document[key], **copy.deepcopy(value)}
        else:
            document[key] = copy.deepcopy(value)
    return document


def patch_problems(patch) -> list:
    """Why ``patch`` cannot be merged as a game document (empty = it can)."""
    if not isinstance(patch, dict):
        return ["the patch must be an object, e.g. {\"title\": \"Canyon Run\"}"]
    problems = []
    for key, value in patch.items():
        if key in OBJECT_KEYS and value is not None and not isinstance(value, dict):
            problems.append(f"'{key}' must be an object")
        if key in ("title", "description") and value is not None and not isinstance(value, str):
            problems.append(f"'{key}' must be a string")
        if key == "player" and value is not None and value is not False and not isinstance(value, str):
            problems.append("'player' must be an object's name, false for a game with no player, or null to choose it "
                            "automatically")
    return problems


def dumps(value) -> str:
    return json.dumps(json_safe(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False)


# -- Blender side ---------------------------------------------------------------


def stored_document(scene) -> dict:
    return parse(scene.get(DATA_KEY))


def read_document(scene) -> dict:
    """The whole document with every top-level default filled in."""
    return with_defaults(stored_document(scene))


def patch_document(scene, patch: dict) -> dict:
    """Merge ``patch`` into the stored document; returns the new full one."""
    stored = merge_patch(stored_document(scene), json_safe_patch(patch))
    scene[DATA_KEY] = dumps(stored)
    return with_defaults(stored)


def json_safe_patch(patch: dict) -> dict:
    return json_safe(patch) if isinstance(patch, dict) else {}


def write_document(scene, document: dict) -> None:
    scene[DATA_KEY] = dumps(document)
