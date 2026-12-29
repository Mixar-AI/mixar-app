# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A small scene that behaves like Blender's where the game engine depends on
it: ``matrix_world`` is stale until the view layer updates, a child's place is
``parent @ parent_inverse @ basis``, and a copied object is in no collection.

It is a stand-in, not Blender: what it proves is this module's own logic.
"""

import itertools
import re
from types import SimpleNamespace

import numpy as np

GROUND = "Ground"


class Matrix:
    def __init__(self, rows):
        self.a = np.array(rows.a if isinstance(rows, Matrix) else rows, dtype=float)

    @staticmethod
    def Translation(offset):  # noqa: N802 - mathutils' name
        m = np.eye(4)
        m[:3, 3] = list(offset)
        return Matrix(m)

    @staticmethod
    def Identity(size):  # noqa: N802
        return Matrix(np.eye(size))

    def __matmul__(self, other):
        return Matrix(self.a @ other.a)

    def __iter__(self):
        return (Vector(row) for row in self.a.tolist())

    def inverted(self):
        return Matrix(np.linalg.inv(self.a))

    def determinant(self):
        return float(np.linalg.det(self.a))

    def copy(self):
        return Matrix(self.a.copy())


class Vector(list):
    def to_tuple(self, digits):
        return tuple(round(v, digits) for v in self)

    def __neg__(self):
        return Vector(-v for v in self)


class _Column:
    """``mesh.vertices`` and friends: a length and ``foreach_get``."""

    def __init__(self, **arrays):
        self.arrays = arrays

    def __len__(self):
        return len(next(iter(self.arrays.values())))

    def foreach_get(self, name, out):
        out[:] = np.asarray(self.arrays[name]).reshape(-1)


class _Vertices(_Column):
    """... and one by one, for what Blender only gives that way."""

    def __init__(self, mesh):
        super().__init__(co=mesh.points)
        self.weights = mesh.weights

    def __getitem__(self, index):
        if not 0 <= index < len(self):
            raise IndexError(index)
        return SimpleNamespace(index=index, groups=[SimpleNamespace(group=g, weight=w) for g, w in self.weights.get(index, ())])


_COUNT = itertools.count(1)


class Mesh:
    library = shape_keys = None

    def __init__(self, points, faces, materials=()):
        self.points = np.array(points, dtype=float).reshape(-1, 3)
        self.faces = [tuple(f) for f in faces]
        self.materials, self.selected = list(materials), False
        self.layers = {}  # attribute name -> (its type, the property that holds it, an array)
        self.weights = {}  # vertex -> [(group, weight)]
        self.name, self.owners = f"Mesh.{next(_COUNT):03d}", set()  # a name is one mesh's, as in Blender

    users = property(lambda self: len(self.owners))
    vertices = property(_Vertices)
    polygons = property(lambda self: _Column(loop_total=[len(f) for f in self.faces]))
    loop_triangles = property(lambda self: _Column(
        vertices=np.array([(f[0], f[i], f[i + 1]) for f in self.faces for i in range(1, len(f) - 1)]).reshape(-1, 3)))

    @property
    def edges(self):
        pairs = {tuple(sorted((f[i], f[(i + 1) % len(f)]))) for f in self.faces for i in range(len(f))}
        return _Column(vertices=np.array(sorted(pairs), dtype=int).reshape(-1, 2))

    @property
    def attributes(self):
        """As Blender lists them: the mesh itself, then whatever ``layers`` adds."""
        corners = np.array([i for face in self.faces for i in face], dtype=int)
        own = {"position": ("FLOAT_VECTOR", "vector", self.points), ".corner_vert": ("INT", "value", corners),
               ".select_poly": ("BOOLEAN", "value", np.array([self.selected] * len(self.faces)))}
        return [SimpleNamespace(name=name, data_type=kind, data=_Column(**{prop: values}))
                for name, (kind, prop, values) in {**own, **self.layers}.items()]

    def calc_loop_triangles(self):
        pass

    def update(self):
        pass

    def flip_normals(self):
        self.faces = [f[::-1] for f in self.faces]

    def transform(self, matrix, shape_keys=False):
        self.points = self.points @ matrix.a[:3, :3].T + matrix.a[:3, 3]

    def copy(self):
        return Mesh(self.points.copy(), self.faces, self.materials)

    def delete_vertices(self, doomed):
        keep = ~np.asarray(doomed)
        index = np.cumsum(keep) - 1
        self.faces = [tuple(int(index[v]) for v in f) for f in self.faces if all(keep[v] for v in f)]
        self.points = self.points[keep]


class Object:
    library = animation_data = None
    hide_render = hide_viewport = False
    instance_type = 'NONE'
    parent_type = 'OBJECT'
    mode = 'OBJECT'

    def __init__(self, name, data=None, kind=None, location=(0, 0, 0), parent=None):
        self._name, self.scene, self.props = name, None, {}
        self.type = kind or ('MESH' if data is not None else 'EMPTY')
        self._data = None
        self.data = data
        self.parent = parent
        self.modifiers, self.constraints, self.users_collection = [], [], []
        self.empty_display_type, self.empty_display_size, self.rotation_mode = 'PLAIN_AXES', 1.0, 'XYZ'
        self.matrix_parent_inverse = Matrix.Identity(4)
        self.matrix_basis = Matrix.Translation(location)
        self.matrix_world = Matrix.Identity(4)
        self.hidden = False

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, value):
        self._name = self.scene.unique(value, self) if self.scene else value

    @property
    def data(self):
        return self._data

    @data.setter
    def data(self, mesh):
        if self._data is not None:
            self._data.owners.discard(id(self))
        self._data = mesh
        if mesh is not None:
            mesh.owners.add(id(self))

    @property
    def children(self):
        return [o for o in self.scene.objects if o.parent is self] if self.scene else []

    @property
    def bound_box(self):
        lo, hi = self.data.points.min(0), self.data.points.max(0)
        return [[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]

    def _set(self, location=None, turn=None, scale=None):
        parts = getattr(self, "_parts", {"location": (0, 0, 0), "turn": (1, 0, 0, 0), "scale": (1, 1, 1)})
        parts = {**parts, **{k: v for k, v in (("location", location), ("turn", turn), ("scale", scale)) if v is not None}}
        self._parts = parts
        w, x, y, z = parts["turn"]
        m = np.eye(4)
        m[:3, :3] = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                              [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                              [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]) * np.array(parts["scale"])
        m[:3, 3] = parts["location"]
        self.matrix_basis = Matrix(m)

    location = property(None, lambda self, v: self._set(location=v))
    rotation_quaternion = property(None, lambda self, v: self._set(turn=v))
    scale = property(None, lambda self, v: self._set(scale=v))

    def world(self):
        above = self.parent.world() if self.parent is not None else Matrix.Identity(4)
        return above @ self.matrix_parent_inverse @ self.matrix_basis

    def visible_get(self, view_layer=None):
        return not self.hidden

    def evaluated_get(self, _graph):
        return self

    def ray_cast(self, origin, direction, distance=1e9, depsgraph=None):
        """In the object's own space, as Blender's."""
        origin, best = np.asarray(origin, float), None
        for f in self.data.faces:
            for i in range(1, len(f) - 1):
                a, b, c = self.data.points[[f[0], f[i], f[i + 1]]]
                system = np.stack([b - a, c - a, -np.asarray(direction, float)], axis=1)
                if abs(np.linalg.det(system)) < 1e-9 * np.linalg.norm(b - a) * np.linalg.norm(c - a):
                    continue
                u, v, along = np.linalg.solve(system, origin - a)
                if u >= -1e-9 and v >= -1e-9 and u + v <= 1 + 1e-9 and 0 <= along <= distance and (best is None or along < best):
                    best = along
        return (False, None, None, -1) if best is None else (True, origin + best * np.asarray(direction, float), None, 0)

    def animation_data_clear(self):
        self.animation_data = None

    def copy(self):
        other = Object(self._name, self.data, self.type)
        other.matrix_basis, other.matrix_parent_inverse = self.matrix_basis.copy(), self.matrix_parent_inverse.copy()
        other.parent, other.props = self.parent, dict(self.props)
        return other

    def get(self, key, default=None):
        return self.props.get(key, default)

    def keys(self):
        return self.props.keys()

    def __contains__(self, key):
        return key in self.props

    def __setitem__(self, key, value):
        self.props[key] = value

    def __getitem__(self, key):
        return self.props[key]

    def __delitem__(self, key):
        del self.props[key]


class _Objects(list):
    def get(self, name):
        return next((o for o in self if o.name == name), None)


class _Linked:
    """``scene.collection.objects``."""

    def __init__(self, scene):
        self.scene = scene

    def link(self, obj):
        self.scene.add(obj)

    def __iter__(self):
        return iter(self.scene.objects)


class Scene(Object):
    def __init__(self, name="Scene", uid=7):
        super().__init__(name)
        self.objects, self.session_uid = _Objects(), uid
        self.collection = SimpleNamespace(objects=_Linked(self), hide_render=False)

    def unique(self, name, owner=None):
        taken = {o.name for o in self.objects if o is not owner}
        stem, number = re.sub(r"\.\d{3}$", "", name), 1
        while name in taken:
            name, number = f"{stem}.{number:03d}", number + 1
        return name

    def add(self, obj):
        obj._name = self.unique(obj._name)
        obj.scene = self
        obj.users_collection = [self.collection]
        self.objects.append(obj)
        return obj

    def update(self):
        for obj in self.objects:
            obj.matrix_world = obj.world()


# -- shapes -------------------------------------------------------------------------


def box_mesh(lo, hi, materials=()):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    points = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return Mesh(points, faces, materials)


def wheel_mesh(radius=0.33, width=0.22, segments=20):
    """A cylinder with its axle along X, centred on the origin."""
    angles = np.linspace(0, 2 * np.pi, segments, endpoint=False)
    ring = [(radius * np.cos(a), radius * np.sin(a)) for a in angles]
    points = [(s * width / 2, y, z) for s in (-1, 1) for y, z in ring]
    faces = [(i, (i + 1) % segments, segments + (i + 1) % segments, segments + i) for i in range(segments)]
    faces += [tuple(range(segments))[::-1], tuple(range(segments, 2 * segments))]
    return Mesh(points, faces)


def joined(pieces):
    """One mesh out of ``[(mesh, offset)]``."""
    points, faces, count = [], [], 0
    for mesh, offset in pieces:
        points.append(mesh.points + np.array(offset, float))
        faces += [tuple(v + count for v in f) for f in mesh.faces]
        count += len(mesh.points)
    return Mesh(np.vstack(points), faces)


# The car faces -Y, so its left is +X.
WHEELS = {"fl": (0.8, -1.3, 0.33), "fr": (-0.8, -1.3, 0.33), "rl": (0.8, 1.25, 0.33), "rr": (-0.8, 1.25, 0.33)}


def body_mesh():
    return box_mesh((-0.9, -2.1, 0.3), (0.9, 2.1, 1.4))


def add_ground(scene, half=50.0):
    return scene.add(Object(GROUND, Mesh([(-half, -half, 0), (half, -half, 0), (half, half, 0), (-half, half, 0)],
                                         [(0, 1, 2, 3)])))


def add_car(scene, name="Car", names="Wheel.{}", parented=True, location=(0, 0, 0)):
    car = scene.add(Object(name, body_mesh(), location=location))
    for corner, place in WHEELS.items():
        wheel = Object(names.format(corner.upper()), wheel_mesh(), location=place)
        if parented:
            wheel.parent = car
        else:
            wheel.matrix_basis = Matrix.Translation(np.array(place) + np.array(location))
        scene.add(wheel)
    return car


def add_lorry(scene, names, name="Lorry"):
    """Three axles, 1.3 m, 0 m and -1.25 m along; ``names`` for its wheels, left
    and right of each axle from the front."""
    lorry = scene.add(Object(name, body_mesh()))
    places = [(x, y, 0.33) for y in (-1.3, 0.35, 1.25) for x in (0.8, -0.8)]
    for wheel, place in zip(names, places, strict=True):
        scene.add(Object(wheel, wheel_mesh(), location=place, parent=lorry))
    return lorry


def install(monkeypatch, scene):
    """Put ``scene`` behind every ``bpy`` name the module uses."""
    import sys

    import bpy

    from mixar.modules.game_engine.core import mesh_access

    context = SimpleNamespace(
        scene=scene, object=None, view_layer=SimpleNamespace(update=scene.update),
        evaluated_depsgraph_get=lambda: object(), window=None)
    monkeypatch.setattr(bpy, "context", context)
    monkeypatch.setattr(bpy, "data", SimpleNamespace(
        objects=SimpleNamespace(new=lambda name, data: Object(name, data)), collections=[], scenes=[scene],
        meshes=[]))  # the executor counts every mesh's vertices around a script
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace(Matrix=Matrix, Vector=Vector))
    monkeypatch.setattr(mesh_access, "_delete_vertices", lambda mesh, doomed: mesh.delete_vertices(doomed))
    return context


def world_points(obj):
    return obj.data.points @ obj.matrix_world.a[:3, :3].T + obj.matrix_world.a[:3, 3]
