# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What an object is in the game: ``obj["mixar_game"]``, a JSON string
``{"components": {...}, "tags": [...], "active": false}``.

A component on an object covers its whole subtree, and the nearest object with
game data above a part wins, so tag the asset's ROOT, never one of its parts.

An object with no ``mixar_game`` but with the engine-package tags
(``mixar_role``, ``mixar_body``, ``mixar_collision``: ``engine_targets.TAGS``)
gets the matching components, so a scene prepared for another engine plays
here too. Writing ``mixar_game`` ends that: an empty record means "nothing".
"""

from __future__ import annotations

import copy

from ..constants import DATA_KEY
from .document import dumps, json_safe, merge_patch, parse

_LEGACY_BODY = {"static": "static", "rigid": "dynamic", "kinematic": "kinematic"}
_LEGACY_COLLIDER = {"box": "box", "convex": "hull", "mesh": "mesh", "none": "none"}
# Role -> (component, props). A role that is only a label maps to no component.
_LEGACY_ROLE = {
    "player": ("character", {}), "pickup": ("collectible", {}), "spawn": ("spawn", {}),
    "trigger": ("trigger", {}), "bombsite": ("trigger", {}), "hazard": ("hazard", {}),
    "checkpoint": ("checkpoint", {}), "goal": ("goal", {}),
}
# Roles whose body moves by code when no ``mixar_body`` says otherwise.
_LEGACY_KINEMATIC = ("enemy", "ally", "door")
_SENSOR_COMPONENTS = ("collectible", "trigger", "hazard", "checkpoint", "goal", "spawn")


def legacy_entity(tags: dict) -> dict:
    """Engine-package tags (``engine_targets.read_tags``) as entity data."""
    components, labels = {}, []
    role = tags.get("role")
    if role:
        labels.append(role)
        if role in _LEGACY_ROLE:
            kind, props = _LEGACY_ROLE[role]
            components[kind] = dict(props)
    if tags.get("team"):
        labels.append(f"team_{tags['team']}")
    body = tags.get("body")
    if body is None and role in _LEGACY_KINEMATIC:
        body = "kinematic"
    if body is None and (role == "prop" or tags.get("nav") == "walkable"
                         or tags.get("collision") not in (None, "none")):
        body = "static"
    owns_physics = any(kind in components for kind in ("character", *_SENSOR_COMPONENTS))
    if body in _LEGACY_BODY and not owns_physics:
        components["body"] = {"type": _LEGACY_BODY[body]}
        collider = _LEGACY_COLLIDER.get(tags.get("collision"))
        if collider:
            components["body"]["collider"] = collider
    return {"components": components, "tags": labels}


def normalise(data) -> dict:
    """Stored or given entity data in its one shape."""
    data = data if isinstance(data, dict) else {}
    components = data.get("components")
    components = components if isinstance(components, dict) else {}
    result = {
        "components": {str(kind): (props if isinstance(props, dict) else {})
                       for kind, props in components.items()},
        "tags": list(dict.fromkeys(str(tag) for tag in (data.get("tags") or []) if str(tag).strip())),
    }
    if data.get("active") is False:
        result["active"] = False
    return result


def is_entity(data) -> bool:
    return bool(data and (data.get("components") or data.get("tags")))


def _props(value) -> dict:
    return value if isinstance(value, dict) else {}


def merged(existing: dict, *, components=None, tags=None, active=None, replace: bool = False) -> dict:
    """``existing`` with a change laid over it.

    Without ``replace``, props merge into the component that is there (a null
    prop goes back to its default, a null component is removed) and tags are
    added. With ``replace`` the given components and tags are all there is.
    """
    result = normalise({}) if replace else copy.deepcopy(normalise(existing))
    for kind, props in (components or {}).items():
        kind = str(kind)
        if props is None or props is False:
            result["components"].pop(kind, None)
        else:
            result["components"][kind] = merge_patch(result["components"].get(kind, {}), _props(props))
    if tags is not None:
        tags = [tags] if isinstance(tags, str) else tags
        result["tags"] = list(dict.fromkeys([*result["tags"], *(str(tag) for tag in tags)]))
    if active is not None:
        result.pop("active", None)
        if active is False:
            result["active"] = False
    return normalise(json_safe(result))


def nearest_entity(name: str, parents: dict, entities) -> str | None:
    """The entity ``name`` belongs to: itself or its nearest ancestor in
    ``entities``. ``parents``: object name -> parent name or None."""
    seen = set()
    while name is not None and name not in seen:
        if name in entities:
            return name
        seen.add(name)
        name = parents.get(name)
    return None


# -- Blender side ---------------------------------------------------------------


def read_entity(obj) -> dict:
    """The object's entity data (its own record, else its legacy tags)."""
    raw = obj.get(DATA_KEY)
    if raw is not None:
        return normalise(parse(raw))
    from mixar.modules.space_mixie_chat.core.engine_targets import read_tags

    tags, _issues = read_tags(obj)
    return normalise(legacy_entity(tags)) if tags else normalise({})


def has_legacy_tags(obj) -> bool:
    from mixar.modules.space_mixie_chat.core.engine_targets import TAG_PREFIX, TAGS

    return any(obj.get(TAG_PREFIX + key) is not None for key in TAGS)


def write_entity(obj, data: dict) -> dict:
    """Store ``data``; returns it in its stored shape."""
    data = normalise(json_safe(data))
    if is_entity(data) or has_legacy_tags(obj):
        obj[DATA_KEY] = dumps(data)
    elif obj.get(DATA_KEY) is not None:
        del obj[DATA_KEY]
    return data


def clear_entity(obj) -> None:
    write_entity(obj, {})


def subtree(obj) -> list:
    """``obj`` and everything under it, parents first."""
    found, queue = [], [obj]
    while queue:
        current = queue.pop(0)
        found.append(current)
        queue.extend(current.children)
    return found


def owner_of(obj):
    """The object whose entity data covers ``obj`` (itself included), or None."""
    current = obj
    while current is not None:
        if is_entity(read_entity(current)):
            return current
        current = current.parent
    return None
