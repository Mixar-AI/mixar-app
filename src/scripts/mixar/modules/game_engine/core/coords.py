# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender space to glTF space, on plain numbers (no ``bpy``, no ``mathutils``).

Blender is Z up, right-handed; glTF is Y up, right-handed. A point maps
``(x, y, z) -> (x, z, -y)``, so Blender's front ``-Y`` is glTF ``+z``, up
``+Z`` is ``+y`` and ``+X`` stays ``+x``. A rotation maps the same way: its
axis is a vector, its angle does not change. A size has no sign: ``(x, z, y)``.

Matrices are nested lists of rows, as ``[list(row) for row in matrix]`` gives.
"""

from __future__ import annotations

import math

import numpy as np

AXES = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")
_VECTORS = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
_PRECISION = 5


def _round(value: float) -> float:
    value = round(float(value), _PRECISION)
    return 0.0 if value == 0 else value  # never -0.0


def position(vector) -> list:
    """A Blender point or direction in glTF space."""
    x, y, z = (float(v) for v in vector)
    return [_round(x), _round(z), _round(-y)]


def size(vector) -> list:
    """A Blender X, Y, Z extent as glTF x, y, z."""
    x, y, z = (abs(float(v)) for v in vector)
    return [_round(x), _round(z), _round(y)]


def rotation(wxyz) -> list:
    """A Blender quaternion ``(w, x, y, z)`` as glTF ``[x, y, z, w]``."""
    w, x, y, z = (float(v) for v in wxyz)
    if w < 0:  # one spelling per rotation
        w, x, y, z = -w, -x, -y, -z
    return [_round(x), _round(z), _round(-y), _round(w)]


def normalise_axis(name) -> str | None:
    """``"-y"``, ``"-Y"``, ``"Y"`` -> ``"-Y"``/``"+Y"``; None when it is no axis."""
    text = str(name or "").strip().upper().replace(" ", "")
    if len(text) == 1 and text in _VECTORS:
        text = "+" + text
    return text if text in AXES else None


def axis_vector(name: str) -> np.ndarray:
    """The unit vector of a Blender axis name."""
    sign = -1.0 if name[0] == "-" else 1.0
    return sign * np.array(_VECTORS[name[1]])


def gltf_axis(name: str) -> str:
    """A Blender axis name as the glTF axis it becomes: ``"-Y" -> "+z"``."""
    vector = position(axis_vector(name))
    index = max(range(3), key=lambda i: abs(vector[i]))
    return ("-" if vector[index] < 0 else "+") + "xyz"[index]


def quaternion_from_euler(degrees) -> tuple:
    """XYZ Euler angles in degrees (Blender's default order) -> ``(w, x, y, z)``."""
    rx, ry, rz = (math.radians(float(v)) / 2 for v in degrees)
    cx, sx, cy, sy, cz, sz = (math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry),
                              math.cos(rz), math.sin(rz))
    return (cx * cy * cz + sx * sy * sz, sx * cy * cz - cx * sy * sz,
            cx * sy * cz + sx * cy * sz, cx * cy * sz - sx * sy * cz)


def quaternion_from_matrix(matrix) -> tuple:
    """A pure rotation (rows) -> ``(w, x, y, z)``."""
    m = np.asarray(matrix, dtype=float)[:3, :3]
    trace = m[0, 0] + m[1, 1] + m[2, 2]
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2
        q = (0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s)
    else:
        i = int(np.argmax([m[0, 0], m[1, 1], m[2, 2]]))
        j, k = (i + 1) % 3, (i + 2) % 3
        s = math.sqrt(max(m[i, i] - m[j, j] - m[k, k] + 1.0, 1e-12)) * 2
        vector = [0.0, 0.0, 0.0]
        vector[i] = 0.25 * s
        vector[j] = (m[j, i] + m[i, j]) / s
        vector[k] = (m[k, i] + m[i, k]) / s
        q = ((m[k, j] - m[j, k]) / s, *vector)
    length = math.sqrt(sum(v * v for v in q)) or 1.0
    return tuple(v / length for v in q)


def decompose(matrix) -> tuple:
    """A 4x4 matrix -> ``(translation, (w, x, y, z), scale)`` in Blender space.

    A mirrored matrix gets a negative X scale, so what is left is a rotation.
    Where one axis is scaled to nothing the other two say how it is turned."""
    m = np.asarray(matrix, dtype=float)
    basis = m[:3, :3]
    scale = np.linalg.norm(basis, axis=0)
    if np.linalg.det(basis) < 0:
        scale = scale * np.array([-1.0, 1.0, 1.0])
    safe = np.where(np.abs(scale) < 1e-12, 1.0, scale)
    turn = basis / safe
    flat = np.flatnonzero(np.abs(scale) < 1e-12)
    if len(flat) == 1:
        turn[:, flat[0]] = np.cross(turn[:, flat[0] - 2], turn[:, flat[0] - 1])
    return (m[:3, 3].tolist(), quaternion_from_matrix(turn), scale.tolist())


def transform_points(matrix, points) -> np.ndarray:
    m = np.asarray(matrix, dtype=float)
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    return points @ m[:3, :3].T + m[:3, 3]


def box_corners(lo, hi) -> np.ndarray:
    return np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1])
                     for z in (lo[2], hi[2])], dtype=float)
