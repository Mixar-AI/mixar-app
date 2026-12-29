# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Texel Density finds UV islands as Select Linked does, in one pass over the mesh.

``get_uv_islands`` runs for real over fake mesh arrays; ``_select_linked_islands``
follows the native operator (``uv_select_linked_multi`` in ``uvedit_select.cc``)
seeded once per island.
"""

import importlib.util
from pathlib import Path
import random
import sys
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

# The texel density package imports this; the root conftest does not stub it.
sys.modules.setdefault("bpy_extras.mesh_utils", MagicMock(name="bpy_extras.mesh_utils"))

from mixar.modules.texel_density.texel import utils  # noqa: E402

LIMIT = 0.0001


class _Items(list):
    """A mesh array: items, plus the bulk read the add-on uses."""

    def foreach_get(self, name, out):
        values = [getattr(item, name) for item in self]
        out[:] = [x for value in values for x in (value if name == "vector" else [value])]


class _Mesh:
    """``faces``: per face, its corners as ``(vertex, (u, v))``."""

    def __init__(self, faces):
        self.faces = faces
        corners = [corner for face in faces for corner in face]
        starts = [sum(len(face) for face in faces[:i]) for i in range(len(faces))]
        self.vertices = _Items([None] * (1 + max(vertex for vertex, _uv in corners)))
        self.loops = _Items(NS(vertex_index=vertex) for vertex, _uv in corners)
        self.polygons = _Items(NS(loop_start=start, loop_total=len(face), select=False)
                               for start, face in zip(starts, faces))
        self.attributes = {".corner_vert": NS(data=_Items(NS(value=v) for v, _ in corners))}
        layer = NS(uv=_Items(NS(vector=uv) for _vertex, uv in corners))
        self.uv_layers = MagicMock(active=layer)


def _select_linked_islands(faces):
    """Blender's vertex map and flood fill, seeded with one face per island."""
    vert_map = {}
    for index, face in enumerate(faces):
        for vertex, uv in face:
            vert_map.setdefault(vertex, []).insert(0, (index, uv))
    points = {}
    for vertex, corners in vert_map.items():
        while corners:
            _face, (u, v) = corners[0]
            same = [c for c in corners if abs(c[1][0] - u) <= LIMIT and abs(c[1][1] - v) <= LIMIT]
            corners = [c for c in corners if c not in same]
            points.setdefault(vertex, []).append([index for index, _uv in same])
    islands, remaining = [], set(range(len(faces)))
    while remaining:
        stack = [min(remaining)]
        linked = set(stack)
        while stack:
            face = stack.pop()
            for vertex, _uv in faces[face]:
                for other in next(p for p in points[vertex] if face in p):
                    if other not in linked:
                        linked.add(other)
                        stack.append(other)
        islands.append(sorted(linked))
        remaining -= linked
    return islands


def _random_faces(rng):
    """A grid of quads and triangles with random seams, overlaps and near misses."""
    size = rng.randint(2, 7)
    charts = [(rng.choice([0.0, 0.0, 0.5, 2.0]), rng.choice([0.0, 0.25])) for _ in range(4)]
    faces = []
    for y in range(size):
        for x in range(size):
            chart = charts[0] if rng.random() < 0.6 else rng.choice(charts)
            ring = [(x, y), (x + 1, y), (x + 1, y + 1), (x, y + 1)]
            corners = []
            for cx, cy in ring:
                nudge = rng.choice([0.0] * 6 + [0.00006, -0.00006, 0.0002, 0.003])
                corners.append((cy * (size + 1) + cx,
                                (cx / size + chart[0] + nudge, cy / size + chart[1])))
            faces.extend([corners] if rng.random() < 0.5
                         else [corners[:3], [corners[0], *corners[2:]]])
    rng.shuffle(faces)
    return faces


def _find_islands(monkeypatch, faces):
    fake = MagicMock()
    fake.app.version = (5, 3, 0)
    fake.context.active_object = NS(data=_Mesh(faces), mode="OBJECT")
    monkeypatch.setattr(utils, "bpy", fake)
    return utils.get_uv_islands(), fake


def test_islands_match_select_linked(monkeypatch):
    for seed in range(200):
        faces = _random_faces(random.Random(seed))
        islands, _fake = _find_islands(monkeypatch, faces)
        assert islands == _select_linked_islands(faces), f"layout {seed}"


@pytest.mark.parametrize("gap, islands", [
    (0.0, [[0, 1]]), (0.00009, [[0, 1]]), (0.00011, [[0], [1]]), (0.5, [[0], [1]])])
def test_corners_of_a_shared_edge_join_within_the_native_distance(monkeypatch, gap, islands):
    faces = [[(0, (0.0, 0.0)), (1, (0.0, 0.1)), (2, (0.1, 0.0))],
             [(1, (gap, 0.1)), (0, (gap, 0.0)), (3, (-0.1, 0.0))]]
    assert _find_islands(monkeypatch, faces)[0] == islands


def test_overlapping_islands_without_a_shared_vertex_stay_apart(monkeypatch):
    uvs = [(0.0, 0.0), (0.0, 0.1), (0.1, 0.0)]
    faces = [list(zip((0, 1, 2), uvs)), list(zip((3, 4, 5), uvs))]
    assert _find_islands(monkeypatch, faces)[0] == [[0], [1]]


def test_the_mode_and_the_selection_are_left_alone(monkeypatch):
    _islands, fake = _find_islands(monkeypatch, _random_faces(random.Random(0)))
    assert fake.ops.mock_calls == []


def _select_operator(monkeypatch):
    """Import the operator file against a real base class (the stub's is a mock)."""
    path = Path(utils.__file__).with_name("add_td_operators.py")
    spec = importlib.util.spec_from_file_location(
        "mixar.modules.texel_density.texel._islands_test", path)
    module = importlib.util.module_from_spec(spec)
    # Keep the shared bpy stub intact across imports and pytest versions.
    fake = MagicMock()
    fake.types.Operator = object
    monkeypatch.setitem(sys.modules, "bpy", fake)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "utils", utils)
    return module


@pytest.mark.parametrize("mode, selected, lookups", [
    ("FACES_BY_TD", [1], 0), ("ISLANDS_BY_TD", [0, 1], 1)])
def test_islands_are_looked_up_only_to_select_islands(monkeypatch, mode, selected, lookups):
    module = _select_operator(monkeypatch)
    faces = [[(0, (0.0, 0.0)), (1, (0.0, 0.1)), (2, (0.1, 0.0))],
             [(1, (0.0, 0.1)), (0, (0.0, 0.0)), (3, (-0.1, 0.0))],
             [(4, (0.5, 0.5)), (5, (0.5, 0.6)), (6, (0.6, 0.5))]]
    mesh = _Mesh(faces)
    body = MagicMock(type="MESH", data=mesh, mode="OBJECT")
    context = MagicMock(active_object=body, selected_objects=[body], object=body)
    context.scene.td = NS(select_mode=mode, select_type="EQUAL", select_value="2.0",
                          select_threshold="0.5")
    fake = MagicMock(context=context)
    fake.app.version = (5, 3, 0)
    monkeypatch.setattr(module, "bpy", fake)
    monkeypatch.setattr(module, "bmesh", MagicMock())
    monkeypatch.setattr(module, "find_image_editor_area", lambda _context: None)
    monkeypatch.setattr(utils, "bpy", fake)
    monkeypatch.setattr(utils, "get_tdcore_wrapper", lambda: None)
    monkeypatch.setattr(utils, "print_execution_time", lambda *_args: None)
    # Texel density and UV area per face; the two joined faces average 1.7.
    monkeypatch.setattr(utils, "calculate_td_area_to_list",
                        lambda _lib: [(1.2, 0.1), (2.2, 0.1), (9.0, 0.1)])
    find = MagicMock(return_value=[[0, 1], [2]])
    monkeypatch.setattr(utils, "get_uv_islands", find)
    module.SelectByTDOrUVSpace().execute(context)
    assert [i for i, face in enumerate(mesh.polygons) if face.select] == selected
    assert find.call_count == lookups
