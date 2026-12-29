# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only target highlight. Reuse projected edges while hovering over the same object."""
from mathutils import Vector

from . import projection


def _boundary(xy, triangles):
    """Find open boundaries and front/back transitions, ignoring coplanar diagonals."""
    import numpy as np
    a, b, c = xy[triangles].transpose(1, 0, 2)
    u, v = b-a, c-a
    front = u[:, 0]*v[:, 1] > u[:, 1]*v[:, 0]
    edges = np.stack((triangles, np.roll(triangles, 1, axis=1)), axis=2).reshape(-1, 2)
    edges.sort(axis=1)
    keys = edges[:, 0].astype(np.int64)*len(xy) + edges[:, 1]
    order = keys.argsort()
    keys = keys[order]
    faces = front[order // 3]
    first = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
    last = np.r_[first[1:], len(order)] - 1
    contour = first[(first == last) | (faces[first] != faces[last])]
    return xy[edges[order[contour]].ravel()]


def _mesh_lines(mesh, matrix, rv, region):
    # Bounded native array reads. Dense assets use constant-cost corner brackets.
    if not (0 < len(mesh.loops) <= 24000 and 0 < len(mesh.vertices) <= 16000):
        return None
    import numpy as np
    coords = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", coords.ravel())
    transform = np.asarray(rv.perspective_matrix @ matrix, dtype=np.float32)
    clip = coords @ transform[:, :3].T + transform[:, 3]
    if (clip[:, 3] <= 1e-5).any():
        return None
    xy = (clip[:, :2] / clip[:, 3:] + 1) * (region.width*.5, region.height*.5)
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    if not len(triangles):
        return None
    mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
    lines = _boundary(xy, triangles)
    if 0 < len(lines) <= 4096 and np.isfinite(lines).all():
        return lines.tolist()
    return None


def lines(obj, matrix, region, rv):
    if obj.type == 'MESH' and obj.data:
        edges = _mesh_lines(obj.data, matrix, rv, region)
        if edges:
            return edges
    points = [projection.project_point(region, rv, matrix @ Vector(c)) for c in obj.bound_box]
    points = [p for p in points if p]
    if not points:
        return []
    xs, ys = zip(*points)
    left, right = max(min(xs), 3), min(max(xs), region.width-3)
    bottom, top = max(min(ys), 3), min(max(ys), region.height-3)
    size = min(24, (right-left)/4, (top-bottom)/4)
    edges = []
    for x, dx in ((left, size), (right, -size)):
        for y, dy in ((bottom, size), (top, -size)):
            edges.extend([(x, y+dy), (x, y), (x, y), (x+dx, y)])
    return edges


def draw(edges, scale, color):
    import gpu
    from gpu_extras.batch import batch_for_shader
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    shader.bind()
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", 1.5*scale)
    shader.uniform_float("color", color)
    batch_for_shader(shader, 'LINES', {"pos": edges}).draw(shader)
