# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Markers: Empties that stand for spawn points, trigger volumes, checkpoints
and coins. They are not in the GLB; the manifest carries them.

A volume's size IS the Empty's scale (a unit cube Empty scaled to the volume),
so what you see is what triggers, and scaling it in the viewport resizes it.
Its ``body`` therefore has no ``size``: the build reads it from the scale.
"""

from __future__ import annotations

from .coords import quaternion_from_euler
from .entities import merged, read_entity, write_entity
from .params import GameError, number, vector
from .schema import COMPONENTS, MARKER_KINDS, VOLUME_KINDS, check_components

# Blender X, Y, Z metres: width, depth, height for something faced along Y.
DEFAULT_SIZE = {
    "checkpoint": (12.0, 2.0, 5.0), "goal": (12.0, 2.0, 5.0), "trigger": (4.0, 4.0, 3.0),
    "hazard": (4.0, 4.0, 1.0), "collectible": (0.6, 0.6, 0.6), "spawn": (1.0, 1.0, 1.0),
}


def marker_size(kind: str, size) -> list:
    if size is None:
        return list(DEFAULT_SIZE[kind])
    if isinstance(size, (int, float)) and not isinstance(size, bool):
        size = [size] * 3
    size = [abs(v) for v in vector(size, "size")]
    if sorted(size)[1] <= 0:
        raise GameError("size must be larger than zero on at least two axes")
    return [max(v, 0.01) for v in size]  # a flat one can still be seen and turned; the engine gives it some thickness


def marker_rotation(rotation) -> tuple:
    """Degrees: one number is a turn about Z, three are X, Y, Z."""
    if rotation is None:
        return (1.0, 0.0, 0.0, 0.0)
    if isinstance(rotation, (int, float)) and not isinstance(rotation, bool):
        rotation = [0.0, 0.0, rotation]
    return quaternion_from_euler(vector(rotation, "rotation"))


def marker_components(kind: str, props: dict) -> tuple[dict, list]:
    """``(components, warnings)`` for a marker of ``kind`` with ``props``."""
    known, warnings, own = COMPONENTS[kind], [], {}
    for key, value in props.items():
        if key in known:
            own[key] = value
        else:
            warnings.append(f"Ignored '{key}': a {kind} has {', '.join(known)}.")
    if kind == "checkpoint" and own.get("index") is not None:
        own["index"] = int(number(own["index"], "index"))
    components = {kind: own}
    if kind in VOLUME_KINDS:
        components["body"] = {"type": "static", "sensor": True, "collider": "box"}
    errors, more = check_components(components, "marker")
    if errors:
        raise GameError(" ".join(errors))
    return components, warnings + more


def next_checkpoint(scene) -> int:
    used = [data["components"]["checkpoint"].get("index", 0) for data in map(read_entity, scene.objects)
            if "checkpoint" in data["components"]]
    return int(max((i for i in used if isinstance(i, (int, float))), default=-1)) + 1


def add_marker(scene, kind, name, location, size=None, rotation=None, props=None) -> dict:
    import bpy

    kind = str(kind or "").strip().lower()
    if kind not in MARKER_KINDS:
        raise GameError(f"'{kind}' is not a marker; use one of {', '.join(MARKER_KINDS)}.")
    asked = str(name or "").strip()
    name = asked or kind.capitalize()
    place = vector(location, "location")
    if place is None:
        raise GameError("location is needed: [x, y, z] in Blender metres")
    extent, turn = marker_size(kind, size), marker_rotation(rotation)
    props = dict(props or {})
    # Only a marker of this kind, asked for by its name, is moved. Any other
    # object that has the name is the user's, whatever game data it carries.
    existing = scene.objects.get(asked) if asked else None
    data = read_entity(existing) if existing is not None else {"components": {}}
    update = existing is not None and existing.type == 'EMPTY' and not len(existing.children) \
        and kind in data["components"]
    if kind == "checkpoint" and props.get("index") is None:
        old = data["components"]["checkpoint"] if update else {}
        props["index"] = old.get("index", next_checkpoint(scene))
    components, warnings = marker_components(kind, props)
    if update:
        marker = existing
    else:
        marker = bpy.data.objects.new(name, None)
        scene.collection.objects.link(marker)
        if asked and marker.name != name:
            warnings.append(f"'{name}' was taken, so the marker is called '{marker.name}'.")
    marker.location = place
    marker.rotation_mode = 'QUATERNION'
    marker.rotation_quaternion = turn
    if kind == "spawn":
        marker.empty_display_type, marker.empty_display_size = 'ARROWS', max(extent)
        marker.scale = (1.0, 1.0, 1.0)
    else:
        # A display size of 0.5 draws a 1 m cube (or a ball 1 m across).
        marker.empty_display_type = 'SPHERE' if kind == "collectible" else 'CUBE'
        marker.empty_display_size = 0.5
        marker.scale = extent
    # What else the user or a script gave it (a mover, tags) stays.
    write_entity(marker, {**data, "components": {**data["components"], **components}} if update
                 else merged({}, components=components, tags=[], replace=True))
    return {"object": marker.name, "kind": kind, "location": place, "size": extent,
            "components": components, "warnings": warnings}
