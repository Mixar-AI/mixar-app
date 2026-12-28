# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``setup_world`` and ``setup_character``."""

from __future__ import annotations

import numpy as np

from ..constants import COLLIDER_TRIANGLE_WARNING, OBJECT_COLLIDER_TRIANGLE_WARNING
from . import mesh_access as access
from .colliders import Piece, choose_collider, fill_ratio, is_not_solid
from .coords import transform_points
from .document import read_document
from .entities import merged, owner_of, read_entity, subtree, write_entity
from .params import GameError
from .players import has_no_player, make_player
from .schema import COMPONENTS, check_components
from .wheel_names import tokens

MAX_FILL_VERTICES = 200_000  # over this the volume is not worth its time: it is no prop


def _topmost_free(meshes) -> list:
    """The meshes that belong to no entity, each once: a mesh under another
    free mesh is covered by the one above it."""
    free = {obj for obj in meshes if owner_of(obj) is None}

    def covered(obj):
        parent = obj.parent
        while parent is not None:
            if parent in free:
                return True
            parent = parent.parent
        return False

    return [obj for obj in meshes if obj in free and not covered(obj)]


def _measure(obj, graph) -> Piece | None:
    """World size, triangles and fill of ``obj`` with everything under it."""
    parts = [o for o in subtree(obj) if o.type == 'MESH' and (o is obj or owner_of(o) is None)]
    clouds, faces, triangles, offset = [], [], 0, 0
    for part in parts:
        mesh = access.evaluated_mesh(part, graph)
        if mesh is None or not len(mesh.polygons):
            continue
        triangles += access.triangle_count(mesh)
        points = transform_points(access.rows(part.matrix_world), access.points_of(mesh))
        if offset + len(points) <= MAX_FILL_VERTICES:
            faces.append(access.triangles_of(mesh) + offset)
        offset += len(points)
        clouds.append(points)
    if not clouds:
        return None
    cloud = np.vstack(clouds)
    fill = fill_ratio(cloud, np.vstack(faces)) if len(faces) == len(clouds) else None
    return Piece(obj.name, tuple((cloud.max(0) - cloud.min(0)).tolist()), triangles, fill)


def setup_world(scene, names=None) -> dict:
    from mixar.modules.web_publish.core.glb_export import visible_meshes

    access.object_mode()
    access.refresh()
    visible = visible_meshes(scene)
    if names is not None:
        wanted = {part for name in names for part in subtree(access.find_object(scene, name))}
        visible = [obj for obj in visible if obj in wanted]
        if not visible:
            raise GameError("None of those objects is a visible mesh, so nothing was given a collider.")
    graph = access.depsgraph()
    # Decide everything first: giving one object a body makes it an owner.
    chosen, skipped = [], []
    for obj in _topmost_free(visible):
        piece = _measure(obj, graph)
        if piece is None:
            skipped.append({"object": obj.name, "why": "it has no faces"})
            continue
        if names is None and is_not_solid(piece):
            skipped.append({"object": obj.name, "why": "its name says nothing should bump into it"})
            continue
        chosen.append((obj, piece, choose_collider(piece)))
    colliders, triangles, heavy = {}, 0, []
    for obj, piece, collider in chosen:
        write_entity(obj, merged(read_entity(obj), components={"body": {"type": "static", "collider": collider}}))
        colliders[collider] = colliders.get(collider, 0) + 1
        if collider == "mesh":
            triangles += piece.triangles
            if piece.triangles > OBJECT_COLLIDER_TRIANGLE_WARNING:
                heavy.append((piece.triangles, obj.name))
    warnings = []
    if triangles > COLLIDER_TRIANGLE_WARNING or heavy:
        heaviest = ", ".join(f"{name} ({count:,})" for count, name in sorted(heavy, reverse=True)[:5])
        warnings.append(f"The exact colliders have {triangles:,} triangles, which is slow to load in a browser. "
                        f"{'Heaviest: ' + heaviest + '. ' if heaviest else ''}Give props collider 'box' or 'hull' "
                        "with set_entities, or decimate them.")
    grounded = any(max(piece.size[:2]) > 8 for _obj, piece, _c in chosen)
    if not grounded and names is None and not has_no_player(read_document(scene)):
        warnings.append("Nothing here is large enough to be the ground: without one everything falls.")
    return {"static": len(chosen), "colliders": colliders, "collider_triangles": triangles,
            "objects": [obj.name for obj, _p, _c in chosen][:60], "skipped": skipped[:20], "warnings": warnings}


# -- character ----------------------------------------------------------------------

_CLIP_WORDS = {
    "idle": ("idle", "stand", "standing", "breathing"), "walk": ("walk", "walking"),
    "run": ("run", "running", "sprint", "jog"), "jump": ("jump", "jumping", "leap"),
    "fall": ("fall", "falling", "airborne"),
}


def match_clips(names) -> dict:
    """Animation names -> the character's five slots, the shortest name winning
    (``walk`` over ``walk_injured_left``)."""
    found = {}
    for slot, words in _CLIP_WORDS.items():
        matches = [name for name in names if set(tokens(name)) & set(words)]
        if matches:
            found[slot] = min(matches, key=lambda name: (len(name), name))
    return found


def capsule(width: float, depth: float, height: float) -> dict:
    """A capsule for a body of this size. Arms held out make a character wide,
    so the narrower side and the height decide the radius."""
    radius = min(max(min(width, depth) / 2, 0.14 * height), 0.24 * height)
    return {"height": round(height, 3), "radius": round(radius, 3)}


def _clip_names(objects) -> list:
    names = []
    for obj in objects:
        data = getattr(obj, "animation_data", None)
        if data is None:
            continue
        if data.action is not None:
            names.append(data.action.name)
        names += [track.name for track in data.nla_tracks]
    return list(dict.fromkeys(names))


def _root(obj):
    """A character is its rig: from a skinned mesh go to its armature, and to
    an Empty that holds nothing else."""
    if obj.type == 'MESH':
        rigs = [m.object for m in obj.modifiers if m.type == 'ARMATURE' and m.object is not None]
        if rigs:
            obj = rigs[0]
    while obj.parent is not None and (obj.parent.type == 'ARMATURE'
                                      or (obj.parent.type == 'EMPTY' and len(obj.parent.children) == 1)):
        obj = obj.parent
    return obj


def _apply_scale(root) -> None:
    """Move a scale left by an import or a resize into the mesh, so the object
    is in metres; its place and heading stay. A rig, an animated or a linked
    object keeps its scale, and that is no fault: the engine moves a character
    whole, and its height and radius are metres of the world."""
    matrix = np.asarray(access.rows(root.matrix_world))
    frame = access.unscaled(matrix)
    if frame is None:
        raise GameError(f"'{root.name}' has a zero scale; give it a real size first.")
    if np.abs(np.linalg.norm(matrix[:3, :3], axis=0) - 1).max() > 1e-4 and not access.bake_blocker(root):
        access.bake_into_data(root, np.linalg.inv(frame) @ matrix)
        access.refresh()


def setup_character(scene, name, player=True, options=None) -> dict:
    options = {key: value for key, value in (options or {}).items() if value is not None}
    known, warnings = COMPONENTS["character"], []
    unknown = [key for key in options if key not in known]
    if unknown:
        warnings.append(f"Ignored unknown options: {', '.join(unknown)}. Known: {', '.join(known)}.")
    options = {key: value for key, value in options.items() if key in known}
    errors, _more = check_components({"character": options}, str(name))
    if errors:
        raise GameError("; ".join(errors) + ".")
    access.object_mode()
    access.refresh()
    given = access.find_object(scene, name)
    root = _root(given)
    if root is not given:
        warnings.append(f"'{given.name}' is part of '{root.name}': the character was set on '{root.name}'.")
    _apply_scale(root)
    box = access.world_bounds(root, access.depsgraph())
    if box is None:
        raise GameError(f"'{root.name}' has no mesh in it: pass the character's root object.")
    width, depth, height = (float(v) for v in box[1] - box[0])
    if not 0.3 <= height <= 4.0:
        warnings.append(f"The character is {height:.2f} m tall: scale it to real size (a person is about 1.8 m) and "
                        "run setup_character again.")
    # The engine stands a character on its origin.
    origin = np.asarray(access.rows(root.matrix_world))[:3, 3]
    feet = np.array([(box[0][0] + box[1][0]) / 2, (box[0][1] + box[1][1]) / 2, box[0][2]])
    off_centre = np.hypot(*(origin - feet)[:2]) > 0.25 * height
    if abs(origin[2] - feet[2]) > 0.04 * height or off_centre:
        target = feet if off_centre else np.array([origin[0], origin[1], feet[2]])
        blocker = access.bake_blocker(root)
        if blocker:
            warnings.append(f"The origin of '{root.name}' is not at its feet and could not be moved because {blocker}: "
                            "it will float or sink. Put its origin between its feet.")
        else:
            matrix = np.asarray(access.rows(root.matrix_world))
            shift = np.eye(4)
            shift[:3, 3] = -(np.linalg.inv(matrix) @ np.append(target, 1.0))[:3]
            access.bake_into_data(root, shift)
            access.refresh()
    component = {"controls": "player" if player else "none", **capsule(width, depth, height)}
    clips = match_clips(_clip_names(subtree(root)))
    if clips:
        component["animations"] = clips
    component.update(options)
    for obj in subtree(root):  # it owns its body, as a vehicle does
        data = read_entity(obj)
        if "body" in data["components"] or "vehicle" in data["components"]:
            data["components"].pop("body", None)
            data["components"].pop("vehicle", None)
            write_entity(obj, data)
    data = write_entity(root, merged(read_entity(root), components={"character": component}))
    if player:
        warnings += make_player(scene, root)
    return {"object": root.name, "height": component["height"], "radius": component["radius"],
            "animations": component.get("animations") or {}, "component": data["components"]["character"],
            "warnings": warnings}
