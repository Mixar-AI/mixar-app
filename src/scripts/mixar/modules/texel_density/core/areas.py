# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""World and UV areas indexed by polygon, using Blender's actual triangulation."""

import numpy as np

# Bound the temporary point and cross-product arrays on dense meshes.
_TRIANGLE_BATCH = 65536


def face_areas(obj, uvs=None):
    """Return geometry and optional UV areas in the same order as mesh.polygons."""
    mesh = obj.data
    n = len(mesh.polygons)
    if not n:
        return np.empty(0), np.empty(0) if uvs is not None else None
    mesh.calc_loop_triangles()
    triangles = mesh.loop_triangles
    count = len(triangles)
    corners = np.empty(count * 3, dtype=np.int32)
    triangles.foreach_get("loops", corners)
    corners = corners.reshape(-1, 3)
    faces = np.empty(count, dtype=np.int32)
    mesh.loop_triangle_polygons.foreach_get("value", faces)

    vertex = np.empty(len(mesh.loops), dtype=np.int32)
    # Read Blender's built-in attributes directly, avoiding per-element
    # RNA conversion through MeshLoop and MeshVertex.
    mesh.attributes[".corner_vert"].data.foreach_get("value", vertex)
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.attributes["position"].data.foreach_get("vector", coords)
    # Translation cancels, but scale, skew and reflection all matter.
    coords = coords.reshape(-1, 3) @ np.asarray(obj.matrix_world.to_3x3(), dtype=np.float64).T
    world = np.empty(count, dtype=np.float64)
    if uvs is not None:
        uvs = uvs.reshape(-1, 2).astype(np.float64, copy=False)
        uv = np.empty(count, dtype=np.float64)

    for start in range(0, count, _TRIANGLE_BATCH):
        batch = slice(start, start + _TRIANGLE_BATCH)
        loops = corners[batch]
        a, b, c = vertex[loops].T
        cross = np.cross(coords[b] - coords[a], coords[c] - coords[a])
        world[batch] = 0.5 * np.sqrt(np.einsum("ij,ij->i", cross, cross))
        if uvs is not None:
            a, b, c = loops.T
            u, v = uvs[b] - uvs[a], uvs[c] - uvs[a]
            uv[batch] = 0.5 * np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])

    return (np.bincount(faces, weights=world, minlength=n),
            np.bincount(faces, weights=uv, minlength=n) if uvs is not None else None)


def density_rows(world, uv, scale, units):
    """One [density, UV area] row per polygon, including degenerate faces."""
    valid = (world > 0) & (uv > 0)
    result = np.empty((len(world), 2), dtype=np.float64)
    result[:, 0] = 0.0001
    result[valid, 0] = scale * np.sqrt(uv[valid] / world[valid])
    result[:, 0] *= {"1": 100.0, "2": 2.54, "3": 30.48}.get(units, 1.0)
    result[:, 1] = uv
    return result
