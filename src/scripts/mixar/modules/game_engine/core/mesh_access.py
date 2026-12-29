# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Thin ``bpy`` readers and the few mesh edits the setup functions make.

Main thread only. Reads return numpy arrays and nested lists so the deciding
code (``wheel_geometry``, ``colliders``, ``validation``) never sees ``bpy``.
"""

from __future__ import annotations

import zlib

import numpy as np

from .coords import transform_points
from .entities import subtree
from .params import GameError


def rows(matrix) -> list:
    """A ``mathutils`` matrix as nested lists."""
    return [[float(v) for v in row] for row in matrix]


def unscaled(matrix) -> np.ndarray | None:
    """A world matrix without its scale: the object's own axes, in metres. None
    for an object of no size."""
    frame = np.array(matrix, dtype=float)
    scale = np.linalg.norm(frame[:3, :3], axis=0)
    if not (scale > 1e-9).all():
        return None
    frame[:3, :3] /= scale
    return frame


def find_object(scene, name) -> object:
    obj = scene.objects.get(str(name or ""))
    if obj is None:
        import difflib

        close = difflib.get_close_matches(str(name), [o.name for o in scene.objects], n=3, cutoff=0.5)
        hint = f" Close names: {', '.join(close)}." if close else ""
        raise GameError(f"There is no object called '{name}' in this scene.{hint}")
    return obj


def object_mode() -> None:
    """Leave Edit or Paint mode: mesh data is stale while it is being edited."""
    import bpy

    active = getattr(bpy.context, "object", None)
    if active is not None and getattr(active, "mode", "OBJECT") != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


def refresh() -> None:
    """Bring ``matrix_world`` up to date: an object made or moved earlier in
    the same script still has its old one."""
    import bpy

    bpy.context.view_layer.update()


def depsgraph():
    import bpy

    return bpy.context.evaluated_depsgraph_get()


def evaluated_mesh(obj, graph):
    """The mesh the export writes (modifiers applied); None for a non-mesh."""
    if obj.type != 'MESH':
        return None
    try:
        return obj.evaluated_get(graph).data
    except (RuntimeError, ReferenceError):
        return obj.data


def points_of(mesh) -> np.ndarray:
    count = len(mesh.vertices)
    flat = np.empty(count * 3, dtype=np.float32)
    if count:
        mesh.vertices.foreach_get("co", flat)
    return flat.reshape(-1, 3).astype(np.float64)


# The type of a mesh attribute -> the property to read, how many numbers it has and which.
_ATTRIBUTES = {
    "FLOAT": ("value", 1, np.float32), "INT": ("value", 1, np.int32), "BOOLEAN": ("value", 1, bool),
    "INT8": ("value", 1, np.int8), "FLOAT2": ("vector", 2, np.float32), "FLOAT_VECTOR": ("vector", 3, np.float32),
    "INT32_2D": ("value", 2, np.int32), "INT16_2D": ("value", 2, np.int16), "FLOAT_COLOR": ("color", 4, np.float32),
    "BYTE_COLOR": ("color", 4, np.float32), "QUATERNION": ("value", 4, np.float32),
}
_FACES = (".corner_vert", ".edge_verts")  # other names with a dot in front are selections and caches
_ZERO_IS_NONE = ("material_index", "sharp_face", "sharp_edge")  # made on first use


def checksum(data, name: str, width: int, kind) -> int:
    """Of one property of every item; 0 when all of it is 0. A CRC: two buffers
    that differ in one number never have the same, and it costs a hundredth of
    a SHA here."""
    values = np.empty(len(data) * width, dtype=kind)
    if len(values):
        data.foreach_get(name, values)
    return zlib.crc32(values) if values.any() else 0


def contents(mesh, whole: bool = True) -> list:
    """What a mesh holds, attribute by attribute: places, faces, normals, sharp
    edges, materials, UVs, colours. Not ``whole``: places and materials, and
    how many there are of the others."""
    out = []
    for attribute in mesh.attributes:
        name, kind, data = attribute.name, attribute.data_type, attribute.data
        if name.startswith(".") and name not in _FACES:
            continue
        read = kind in _ATTRIBUTES and (whole or name in ("position", "material_index"))
        found = checksum(data, *_ATTRIBUTES[kind]) if read else None
        if found != 0 or name not in _ZERO_IS_NONE:
            out.append([name, kind, len(data), found])
    return sorted(out, key=lambda mark: mark[0])


def point_marks(owner) -> list:
    """The points of a spline, a lattice, a metaball or hair: every number that
    can be set on them."""
    if hasattr(owner, "attributes"):
        return contents(owner)
    found = []
    for name in ("bezier_points", "points", "elements"):
        items = getattr(owner, name, None)
        for prop in items[0].bl_rna.properties if items else ():
            if prop.type == 'FLOAT' and not prop.is_readonly:
                found.append([name, prop.identifier, checksum(items, prop.identifier, max(prop.array_length, 1), np.float32)])
    return found


def weights(mesh, whole: bool = True) -> int:
    """A checksum of the vertex groups' weights, or of 256 vertices' of them:
    Blender only gives them out one by one."""
    count = len(mesh.vertices)
    chosen = mesh.vertices if whole else (mesh.vertices[i] for i in range(0, count, max(count // 256, 1)))
    found = [number for v in chosen for g in v.groups for number in (v.index, g.group, g.weight)]
    return zlib.crc32(np.array(found, dtype=np.float32))


def edges_of(mesh) -> np.ndarray:
    count = len(mesh.edges)
    flat = np.empty(count * 2, dtype=np.int32)
    if count:
        mesh.edges.foreach_get("vertices", flat)
    return flat.reshape(-1, 2)


def triangle_count(mesh) -> int:
    count = len(mesh.polygons)
    if not count:
        return 0
    totals = np.empty(count, dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", totals)
    return int(np.clip(totals - 2, 0, None).sum())


def triangles_of(mesh) -> np.ndarray:
    mesh.calc_loop_triangles()
    flat = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    if len(flat):
        mesh.loop_triangles.foreach_get("vertices", flat)
    return flat.reshape(-1, 3)


def subtree_points(objects, frame_inverse, graph) -> np.ndarray:
    """Every mesh vertex of ``objects``, in the frame ``frame_inverse`` maps to."""
    inverse = np.asarray(frame_inverse, dtype=float)
    clouds = [np.zeros((0, 3))]
    for obj in objects:
        mesh = evaluated_mesh(obj, graph)
        if mesh is not None and len(mesh.vertices):
            clouds.append(transform_points(inverse @ np.asarray(rows(obj.matrix_world)), points_of(mesh)))
    return np.vstack(clouds)


def bounds(points) -> tuple | None:
    return (points.min(axis=0), points.max(axis=0)) if len(points) else None


def quick_bounds(obj, frame_inverse) -> tuple | None:
    """An object's bounding box in a frame, from Blender's cached box: cheap,
    and a little too large when the object is turned."""
    if obj.type != 'MESH' or not len(obj.data.vertices):
        return None
    corners = [[float(v) for v in corner] for corner in obj.bound_box]
    matrix = np.asarray(frame_inverse, dtype=float) @ np.asarray(rows(obj.matrix_world))
    return bounds(transform_points(matrix, corners))


def world_bounds(obj, graph) -> tuple | None:
    """World bounds of an object with everything under it."""
    return bounds(subtree_points(subtree(obj), np.eye(4), graph))


def surface_below(obj, graph, point, reach: float) -> float | None:
    """The height of the first surface of mesh ``obj`` straight below the world
    ``point``, or None. Fast for a mesh that is somewhere else."""
    box = quick_bounds(obj, np.eye(4))
    if box is None or any(not box[0][i] - 1e-6 <= point[i] <= box[1][i] + 1e-6 for i in (0, 1)):
        return None
    matrix = np.asarray(rows(obj.matrix_world))
    try:
        inverse = np.linalg.inv(matrix)
    except np.linalg.LinAlgError:  # an object of no size
        return None
    down = -inverse[:3, 2]
    stretch = float(np.linalg.norm(down))  # the ray's reach is measured in the object's own units
    try:
        hit, place, _normal, _index = obj.ray_cast(
            tuple(inverse[:3, :3] @ point + inverse[:3, 3]), tuple(down / stretch), distance=reach * stretch, depsgraph=graph)
    except RuntimeError:  # nothing to hit
        return None
    return float(matrix[2, :3] @ np.asarray(place) + matrix[2, 3]) if hit else None


def single_user_mesh(obj) -> None:
    if obj.type == 'MESH' and obj.data is not None and obj.data.users > 1:
        obj.data = obj.data.copy()


def bake_blocker(obj) -> str:
    """Why the object's own transform cannot be moved into its data, or ``""``."""
    if getattr(obj, "library", None) is not None or getattr(getattr(obj, "data", None), "library", None):
        return "it is linked from another file"
    if obj.type not in ('MESH', 'EMPTY'):
        return f"it is a {obj.type.lower()} object"
    animation = getattr(obj, "animation_data", None)
    if animation is not None and (animation.action or len(animation.nla_tracks) or len(animation.drivers)):
        return "its transform is animated"
    if len(getattr(obj, "constraints", ())):
        return "it has constraints"
    return ""


def bake_advice(obj) -> str:
    """``bake_blocker`` with the step that ends it, or ``""``."""
    blocker = bake_blocker(obj)
    if not blocker:
        return ""
    if "linked" in blocker:
        return f"{blocker}: make the object and its mesh local (obj.make_local(); obj.data.make_local())"
    if "animated" in blocker:
        return f"{blocker}: remove that animation (obj.animation_data_clear()), the engine moves the object"
    if "constraints" in blocker:
        return f"{blocker}: remove them (obj.constraints.clear())"
    return (f"{blocker}: apply it yourself with the object selected and active "
            "(bpy.ops.object.transform_apply(location=False, rotation=True, scale=True))")


def bake_into_data(obj, transform) -> None:
    """Move ``transform`` (4x4 rows) from the object into its data: the object's
    matrix becomes ``M @ transform^-1``, its vertices ``transform @ v``, and
    neither it nor its children move in the world."""
    from mathutils import Matrix

    change = Matrix([list(map(float, row)) for row in np.asarray(transform).tolist()])
    if obj.type == 'MESH':
        single_user_mesh(obj)
        obj.data.transform(change, shape_keys=True)
        if change.determinant() < 0:
            obj.data.flip_normals()
        obj.data.update()
    # Children hang from the matrix that changes: give each the difference.
    for child in obj.children:
        child.matrix_parent_inverse = change @ child.matrix_parent_inverse
    obj.matrix_basis = obj.matrix_basis @ change.inverted()


def attach(child, parent) -> None:
    """Parent ``child`` where it stands."""
    world = child.matrix_world.copy()
    child.parent = parent
    child.parent_type = 'OBJECT'
    child.matrix_parent_inverse = parent.matrix_world.inverted()
    child.matrix_basis = world


# Modifiers a wheel may take along when it is cut out of the body: they work on
# whatever mesh they sit on. A Mirror, an Array or a node tree would not.
_COPYABLE_MODIFIERS = {'SUBSURF', 'BEVEL', 'WEIGHTED_NORMAL', 'EDGE_SPLIT', 'TRIANGULATE', 'SOLIDIFY',
                       'SMOOTH', 'CORRECTIVE_SMOOTH', 'DECIMATE', 'WELD', 'NORMAL_EDIT'}


def split_blocker(obj) -> str:
    if getattr(obj.data, "library", None) is not None:
        return "its mesh is linked from another file"
    if getattr(obj.data, "shape_keys", None) is not None:
        return "it has shape keys"
    names = [m.name for m in obj.modifiers if m.type not in _COPYABLE_MODIFIERS]
    return f"apply its modifiers first ({', '.join(names)})" if names else ""


def _delete_vertices(mesh, doomed) -> None:
    import bmesh

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        geometry = [vertex for vertex, gone in zip(bm.verts, doomed.tolist()) if gone]
        bmesh.ops.delete(bm, geom=geometry, context='VERTS')
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def cut_out(obj, pieces: dict, parent) -> dict:
    """Cut vertex sets out of ``obj`` into objects of their own.

    ``pieces``: ``{key: (name, vertex mask, centre in obj's space)}``. Each
    becomes a child of ``parent`` with its origin at the centre, keeping
    materials, UVs and simple modifiers. Returns ``{key: object}``."""
    from mathutils import Matrix, Vector

    from .entities import clear_entity

    source, made = obj.data, {}
    taken = np.zeros(len(source.vertices), dtype=bool)
    inverse = parent.matrix_world.inverted()
    for key, (name, mask, centre) in pieces.items():
        piece = obj.copy()
        piece.name = name
        piece.data = source.copy()
        piece.data.name = name
        piece.animation_data_clear()
        clear_entity(piece)
        _delete_vertices(piece.data, ~mask)
        offset = Vector([float(v) for v in centre])
        piece.data.transform(Matrix.Translation(-offset))
        for collection in obj.users_collection:
            collection.objects.link(piece)
        piece.parent = parent
        piece.parent_type = 'OBJECT'
        piece.matrix_parent_inverse = Matrix.Identity(4)
        piece.matrix_basis = inverse @ obj.matrix_world @ Matrix.Translation(offset)
        taken |= mask
        made[key] = piece
    single_user_mesh(obj)
    _delete_vertices(obj.data, taken)
    return made
