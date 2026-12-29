# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Which static collider a piece of scenery gets (plain numbers, no ``bpy``).

``mesh`` is exact and hollow, and costs its triangles; ``box`` and ``hull``
are solid and almost free, but fill every hole. So: ground, and anything big
that is not simply a box, is a ``mesh``; small props are a ``box`` when they
fill one and a ``hull`` otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .wheel_names import tokens

_GROUND = {"ground", "floor", "terrain", "road", "roads", "track", "street", "landscape", "ramp",
           "bridge", "hill", "hills", "mountain", "mountains", "island", "path", "platform", "stairs",
           "land", "grid", "tunnel", "arch", "circuit", "highway", "pavement", "sidewalk"}
# Nothing should stop at these. The caller can still name one to make it solid.
_NOT_SOLID = {"sky", "skydome", "skybox", "skysphere", "cloud", "clouds", "decal", "decals", "fog",
              "smoke", "backdrop"}
_PLANTS = {"grass", "flower", "flowers"}  # but a wide "Grass" is a lawn
BOX_FILL = 0.88
HULL_FILL = 0.55
PROP_SIZE = 2.5  # metres: below this a hull is good enough for any shape


@dataclass
class Piece:
    name: str
    size: tuple  # world metres, Blender axes
    triangles: int
    fill: float | None  # enclosed volume over bounding box volume; None when it cannot be told


def is_not_solid(piece: Piece) -> bool:
    words = set(tokens(piece.name))
    if words & _GROUND:
        return False
    return bool(words & _NOT_SOLID or (words & _PLANTS and max(piece.size[:2]) < 8))


def choose_collider(piece: Piece) -> str:
    largest, thinnest = max(piece.size), min(piece.size)
    if set(tokens(piece.name)) & _GROUND or thinnest < 0.002 * max(largest, 1.0):
        return "mesh"
    if piece.fill is not None and piece.fill >= BOX_FILL:
        return "box"
    if largest <= PROP_SIZE:
        return "hull"
    if piece.fill is not None and piece.fill >= HULL_FILL and largest <= 2 * PROP_SIZE:
        return "hull"
    return "mesh"


def fill_ratio(points, triangles) -> float | None:
    """How much of its bounding box a mesh encloses: about 1 for a box, 0.52
    for a ball. None for an open or flat mesh, whose volume means nothing."""
    points = np.asarray(points, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.int64)
    if len(points) < 4 or len(triangles) < 4:
        return None
    centred = points - points.mean(axis=0)
    a, b, c = (centred[triangles[:, i]] for i in range(3))
    # A closed surface has no net area; an open one does.
    normals = np.cross(b - a, c - a)
    area = float(np.linalg.norm(normals, axis=1).sum())
    if area <= 0 or np.linalg.norm(normals.sum(axis=0)) > 0.01 * area:
        return None
    volume = abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum())) / 6
    box = float(np.prod(points.max(axis=0) - points.min(axis=0)))
    return min(volume / box, 1.0) if box > 0 else None
