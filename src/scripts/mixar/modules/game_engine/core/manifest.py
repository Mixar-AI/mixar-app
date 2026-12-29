# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The scene's game data as a ``mixar.game/1`` manifest (contract section 3).

Pure: it takes the document, the entity records ``scene_records`` read, and
the node names the written GLB really holds. An entity whose name is a node in
the file is node-backed; any other is made by the engine from its transform.
Whether Blender calls it a mesh or an Empty does not decide that: an Empty
above a mesh IS in the file, a marker is not.

A record: ``{"name", "kind", "parent", "matrix" (world, rows), "visible",
"hidden", "display_type", "display_size", "data" (entity data), "descendants"
(names)}``.

An entity under another one goes where it goes, and is switched off and
destroyed with it. For one in the file the node tree says so; for a marker the
manifest does: its ``parent`` is the nearest entity above it, whether or not
anything moves that one, because a script or an animation may.
"""

from __future__ import annotations

import copy

import numpy as np

from ..constants import DESCRIPTION_MAX_LENGTH, ENGINE_VERSION, MANIFEST_FORMAT, SCENE_FILE, TITLE_MAX_LENGTH
from .coords import decompose, position, rotation, size
from .entities import nearest_entity
from .game_scripts import entity_scripts, file_name, global_scripts, name_of
from .players import PLAYER_TAG, has_no_player, pick_player
from .schema import VOLUME_KINDS
from .wheel_names import is_wheel_name, names_by_corner

# Kinds the export writes when they are visible. One that is missing is a fault.
EXPORTED_KINDS = ("MESH", "ARMATURE")
# Kinds it leaves out, whoever made them. ``INSTANCE``: an Empty showing a collection.
UNEXPORTED_KINDS = ("CURVE", "CURVES", "SURFACE", "FONT", "META", "POINTCLOUD", "VOLUME", "GREASEPENCIL",
                    "INSTANCE")
# Kinds that are a node when the export writes them, or anything under them.
_NODE_KINDS = (*EXPORTED_KINDS, "EMPTY", "INSTANCE")
_COIN_COLOUR = "#ffc93c"


_CONVERT = {True: "make the instance real", False: "convert it to a mesh"}


def describe_kind(kind: str) -> str:
    return {"INSTANCE": "collection instance", "FONT": "text object", "META": "metaball"}.get(
        kind, f"{kind.lower()} object")


def game_title(document: dict, scene_name: str) -> str:
    title = " ".join(str(document.get("title") or "").split())
    if not title:
        title = "" if str(scene_name).split(".")[0] in ("Scene", "") else str(scene_name)
    return title[:TITLE_MAX_LENGTH] or "Untitled Game"


def number_checkpoints(entities: dict) -> dict:
    """Checkpoints without an ``index`` (from legacy tags) get the next free
    ones, in name order."""
    used = {data["components"]["checkpoint"].get("index") for data in entities.values()
            if "checkpoint" in data["components"]}
    free = (i for i in range(len(entities) + len(used) + 1) if i not in used)
    return {name: next(free) for name in sorted(entities)
            if "checkpoint" in entities[name]["components"]
            and entities[name]["components"]["checkpoint"].get("index") is None}


def resolve_wheels(vehicle: dict, descendants) -> tuple[dict, str]:
    """The ``vehicle`` props with wheel names that are really under this car.

    A duplicated car keeps the original's names (``wheel_fl``) while its parts
    are called ``wheel_fl.001``; a renamed wheel leaves a dead name. Both are
    found again by name; returns ``(props, problem)``."""
    wheels = vehicle.get("wheels")
    if not wheels:
        return vehicle, ""
    under = set(descendants)
    names = list(wheels.values()) if isinstance(wheels, dict) else []
    if len(names) == 4 and all(name in under for name in names):
        return vehicle, ""
    found = names_by_corner([name for name in descendants if is_wheel_name(name)])
    if found:
        return {**vehicle, "wheels": found}, ""
    missing = [str(name) for name in names if name not in under]
    return vehicle, f"its wheels are not under it: {', '.join(missing) or 'four names are needed'}"


def _depth(name: str, parents: dict) -> int:
    depth, seen = 0, set()
    while parents.get(name) is not None and name not in seen:
        seen.add(name)
        name = parents[name]
        depth += 1
    return depth


def nearest_above(name: str, parents: dict, among) -> str | None:
    """The nearest object above ``name`` that is in ``among``."""
    return nearest_entity(parents.get(name), parents, among) if parents.get(name) else None


def _frame(record: dict, in_file: bool) -> np.ndarray:
    """An entity's world frame in the engine, in Blender axes: a node's is its
    whole matrix; the engine keeps an entity it makes itself at scale 1."""
    matrix = np.asarray(record["matrix"], dtype=float)
    if in_file:
        return matrix
    place, turn, _scale = decompose(matrix)
    frame = np.eye(4)
    frame[:3, :3], frame[:3, 3] = _rows(turn), place
    return frame


def _transform(record: dict, above: np.ndarray | None) -> dict:
    """Position and rotation in glTF space, local to the frame ``above``. The
    Empty's own scale is left out: a volume carries its size in its body, and
    nothing here has a mesh to scale. What a scaled parent would do to it is
    undone, so that its metres stay metres."""
    own = _frame(record, False)
    place, turn, scale = decompose(own if above is None else np.linalg.pinv(above) @ own)
    out = {"position": position(place), "rotation": rotation(turn)}
    if max(abs(v - 1) for v in scale) > 1e-4:
        out["scale"] = [round(float(scale[i]), 6) for i in (0, 2, 1)]  # signed: a mirrored parent
    return out


def _rows(wxyz) -> np.ndarray:
    w, x, y, z = wxyz
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def _components(record: dict, entity: dict, checkpoints: dict, problems: list) -> dict:
    name = record["name"]
    components = copy.deepcopy(record["data"]["components"])
    if name in checkpoints:
        components["checkpoint"]["index"] = checkpoints[name]
    if "vehicle" in components:
        components["vehicle"], problem = resolve_wheels(components["vehicle"], record.get("descendants", ()))
        if problem:
            problems.append(f"{name}: {problem}. Run setup_vehicle on it again.")
    for entry in entity_scripts(components):
        script = name_of(entry.get("src"))
        if script:
            entry["src"] = file_name(script)
    if "script" in components:
        components["script"] = {**components["script"], "files": entity_scripts(components)}
        for entry in components["script"]["files"]:
            script = name_of(entry.get("src"))
            entry["src"] = file_name(script) if script else str(entry.get("src"))
    if "node" not in entity:
        _dress_empty(record, entity, components)
    return components


def marker_extent(record: dict) -> list:
    """The volume an Empty draws, in Blender axes and metres: its display size
    is how far it reaches from its centre."""
    _place, _turn, scale = decompose(record["matrix"])
    return [abs(v) * 2 * float(record.get("display_size") or 0.5) for v in scale]


def _dress_empty(record: dict, entity: dict, components: dict) -> None:
    """What an entity with no mesh needs: its volume, and something to see.

    A volume is as large as the Empty is drawn: a ball for a Sphere, a box for
    every other display type. A component that waits for visitors gets one even
    when nobody gave it a ``body``; the engine would make it a 1 m cube."""
    extent = marker_extent(record)
    if "body" not in components and any(kind in components for kind in VOLUME_KINDS):
        components["body"] = {"type": "static", "sensor": True}
    body = components.get("body")
    if isinstance(body, dict) and not any(body.get(key) for key in ("size", "radius", "height")):
        collider = body.get("collider") or "auto"
        if collider == "auto":
            ball = record.get("display_type") == "SPHERE" and max(extent) <= 1.01 * min(extent)
            collider = "sphere" if ball else "box"
        if collider == "sphere":
            body["collider"], body["radius"] = collider, round(max(extent) / 2, 5)
        elif collider != "none":
            body["collider"], body["size"] = collider, size(extent)
    if "collectible" in components:
        radius = round(max(min(extent) / 2, 0.05), 3)
        entity["primitive"] = {"shape": "sphere", "radius": radius, "color": _COIN_COLOUR}


def classify(records: list, nodes=None) -> tuple[list, list, list]:
    """``(records in the game, errors, warnings)``. ``nodes`` are the names the
    written GLB holds; without them, before there is one, the ones it will."""
    if nodes is None:
        nodes = {r["name"] for r in records if r.get("visible", True) and r["kind"] in _NODE_KINDS}
    kept, errors, warnings = [], [], []
    for record in records:
        name, kind = record["name"], record["kind"]
        if name in nodes:
            kept.append(record)
        elif kind in UNEXPORTED_KINDS:
            errors.append(f"{name} is a {describe_kind(kind)}, which is not in the exported scene: "
                          f"{_CONVERT[kind == 'INSTANCE']}.")
        elif kind in EXPORTED_KINDS and record.get("visible", True):
            errors.append(f"{name} is in the game but the exported scene has no node called '{name}'.")
        elif kind in EXPORTED_KINDS:
            warnings.append(f"{name} is hidden, so it is not in the game. Show it to use it.")
        else:
            kept.append(record)
    return kept, errors, warnings


def build_manifest(document: dict, records: list, nodes, *, scene_name: str = "", parents: dict | None = None,
                   engine: str = ENGINE_VERSION, has_scene: bool = True) -> tuple[dict, list, list]:
    """``(manifest, errors, warnings)``. ``parents``: object name -> parent name,
    for every object above an entity; defaults to the records' own parents."""
    parents = parents if parents is not None else {r["name"]: r.get("parent") for r in records}
    nodes = set(nodes)
    kept, errors, warnings = classify(records, nodes)
    by_name = {record["name"]: record for record in kept}
    data = {name: record["data"] for name, record in by_name.items()}
    checkpoints = number_checkpoints(data)
    entities = []
    for record in sorted(kept, key=lambda r: (_depth(r["name"], parents), r["name"])):
        name = record["name"]
        entity = {"id": name}
        if name in nodes:
            entity["node"] = name
        else:
            above = nearest_above(name, parents, by_name)
            entity["transform"] = _transform(record, _frame(by_name[above], above in nodes) if above else None)
            if above:
                entity["parent"] = above
        if record["data"].get("active") is False:
            entity["active"] = False
        # The engine takes whatever is tagged ``player`` for one when none is named.
        tags = [tag for tag in record["data"]["tags"] if not (tag == PLAYER_TAG and has_no_player(document))]
        if tags:
            entity["tags"] = tags
        entity["components"] = _components(record, entity, checkpoints, errors)
        entities.append(entity)
    manifest = {
        "format": MANIFEST_FORMAT,
        "engine": engine,
        "title": game_title(document, scene_name),
        "description": str(document.get("description") or "")[:DESCRIPTION_MAX_LENGTH],
        "scene": SCENE_FILE if has_scene else None,
        "player": pick_player(document, data),
    }
    for key in ("settings", "camera", "input", "rules", "hud", "screens", "theme"):
        manifest[key] = copy.deepcopy(document.get(key) or {})
    manifest["entities"] = entities
    manifest["scripts"] = [file_name(name) for name in global_scripts(document.get("scripts") or {}, data)]
    return manifest, errors, warnings
