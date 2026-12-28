# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""When a build is out of date: the mark of a scene changes with everything
the exported game is made of, and with nothing else."""

from types import SimpleNamespace

import game_fakes as fakes
import numpy as np
import pytest

from mixar.modules.common.render_coordinator import core as renders
from mixar.modules.common.utils import animation
from mixar.modules.game_engine.core import agent_api, scene_records


class Keys(list):
    def foreach_get(self, _name, out):
        out[:] = np.asarray(self, dtype=float).reshape(-1)


def swinging(*keys):
    curve = SimpleNamespace(data_path="location", array_index=2, mute=False, extrapolation="CONSTANT", keyframe_points=Keys(keys))
    return SimpleNamespace(action=SimpleNamespace(name="Swing", curves=[curve]), nla_tracks=[], drivers=[])


def material(name="Paint"):
    return SimpleNamespace(name=name, node_tree=None, use_nodes=False, diffuse_color=(1, 0, 0, 1), roughness=0.5)


@pytest.fixture
def scene(monkeypatch):
    scene = fakes.Scene()
    fakes.install(monkeypatch, scene)
    monkeypatch.setattr(renders, "busy", lambda: False)  # a mock's answer to "is a render running" is yes
    monkeypatch.setattr(animation, "bound_fcurves", lambda binding: binding.action.curves)
    fakes.add_ground(scene)
    fakes.add_car(scene)
    crate = scene.add(fakes.Object("Crate", fakes.box_mesh((0, 0, 0), (1, 1, 1), [material()]), location=(9, 9, 0)))
    crate.animation_data = swinging((1, 0.0), (20, 1.0))
    sun = SimpleNamespace(type="SUN", energy=3.0, color=(1, 1, 1), animation_data=None, owners=set())
    scene.add(fakes.Object("Sun", sun, "LIGHT"))
    lens = SimpleNamespace(type="PERSP", lens=50.0, animation_data=None, owners=set())
    scene.camera = scene.add(fakes.Object("Camera", lens, "CAMERA"))
    scene.add(fakes.Object("Helper", location=(3, 3, 3)))  # an Empty that is in no way part of the game
    agent_api.setup_vehicle("Car")
    agent_api.setup_world()
    agent_api.set_entities([{"object": "Helper", "components": None}])
    scene.add(fakes.Object("Zone", location=(0, -9, 1)))
    agent_api.set_entities([{"object": "Zone", "components": {"trigger": {}}}])
    return scene


def edits(scene):
    get = scene.objects.get
    crate = get("Crate")

    def excluded(view_layer=None):
        raise RuntimeError("not in the view layer")
    return {
        "eye": lambda: setattr(crate, "hidden", True),
        "render icon": lambda: setattr(crate, "hide_render", True),
        "collection": lambda: setattr(scene.collection, "hide_render", True),
        "view layer": lambda: setattr(crate, "visible_get", excluded),
        "a plain mesh nobody set up": lambda: scene.add(fakes.Object("Rock", fakes.box_mesh((0, 0, 0), (1, 1, 1)))),
        "deleted": lambda: scene.objects.remove(crate),
        "moved": lambda: setattr(crate, "matrix_basis", fakes.Matrix.Translation((9, 9, 1))),
        "vertex": lambda: crate.data.points.__setitem__((0, 2), 0.25),
        "faces": lambda: crate.data.faces.pop(),
        "another mesh": lambda: setattr(crate, "data", fakes.box_mesh((0, 0, 0), (2, 1, 1))),
        "another material": lambda: crate.data.materials.__setitem__(0, material("Rust")),
        "material setting": lambda: setattr(crate.data.materials[0], "roughness", 0.9),
        "light": lambda: setattr(get("Sun").data, "energy", 5.0),
        "hidden light": lambda: setattr(get("Sun"), "hidden", True),
        "camera": lambda: setattr(get("Camera").data, "lens", 35.0),
        "active camera": lambda: setattr(scene, "camera", None),
        "marker size": lambda: setattr(get("Zone"), "empty_display_size", 4.0),
        "marker shape": lambda: setattr(get("Zone"), "empty_display_type", "SPHERE"),
        "marker moved": lambda: setattr(get("Zone"), "matrix_basis", fakes.Matrix.Translation((0, -12, 1))),
        "keyframe": lambda: crate.animation_data.action.curves[0].keyframe_points.__setitem__(1, (20, 2.0)),
        "no animation": crate.animation_data_clear,
        "component": lambda: agent_api.set_entities([{"object": "Crate", "components": {"spinner": {}}}]),
        "rules": lambda: agent_api.configure_game({"rules": {"laps": 5}}),
    }


NAMES = ("eye", "render icon", "collection", "view layer", "a plain mesh nobody set up", "deleted", "moved", "vertex", "faces",
         "another mesh", "another material", "material setting", "light", "hidden light", "camera", "active camera",
         "marker size", "marker shape", "marker moved", "keyframe", "no animation", "component", "rules")


@pytest.mark.parametrize("name", NAMES)
def test_an_edit_the_game_would_show(scene, name):
    assert set(edits(scene)) == set(NAMES)
    before = scene_records.fingerprint(scene)
    edits(scene)[name]()
    assert scene_records.fingerprint(scene) != before


def test_what_the_game_would_not_show(scene):
    before = scene_records.fingerprint(scene)
    assert scene_records.fingerprint(scene) == before
    helper = scene.objects.get("Helper")
    helper.matrix_basis, helper.empty_display_size = fakes.Matrix.Translation((7, 7, 7)), 9.0
    assert scene_records.fingerprint(scene) == before
    hidden = scene.add(fakes.Object("Sketch", fakes.box_mesh((0, 0, 0), (1, 1, 1))))
    hidden.hidden = True
    assert scene_records.fingerprint(scene) == before
    agent_api.set_entities([{"object": "Sketch", "components": {"body": {}}}])
    before = scene_records.fingerprint(scene)
    hidden.matrix_basis = fakes.Matrix.Translation((7, 7, 7))
    assert scene_records.fingerprint(scene) == before  # an entity, but not in the file


def test_nothing_is_evaluated_beside_a_render(scene, monkeypatch):
    monkeypatch.setattr(renders, "busy", lambda: True)
    monkeypatch.setattr(scene, "update", lambda: pytest.fail("the render's thread reads the scene"))
    fakes.install(monkeypatch, scene)
    assert scene_records.fingerprint(scene)


@pytest.mark.parametrize("moved", ["Crate", "Post", "Target"])
def test_a_move_just_before_a_render_is_seen_during_it(scene, monkeypatch, moved):
    """In a scene no window shows nothing has brought the world matrices up to
    date yet, and beside the render nothing may."""
    crate, post = scene.objects.get("Crate"), scene.add(fakes.Object("Post", fakes.box_mesh((0, 0, 0), (1, 1, 1))))
    target = scene.add(fakes.Object("Target", location=(5, 5, 5)))
    post.hidden, crate.parent = True, post  # neither is in the game, both have a say in where the crate is
    target.bl_rna = SimpleNamespace(identifier="Object", properties=())
    crate.constraints = [SimpleNamespace(type="COPY_LOCATION", target=target)]
    before = scene_records.fingerprint(scene)
    monkeypatch.setattr(renders, "busy", lambda: True)
    assert scene_records.fingerprint(scene) == before
    obj = scene.objects.get(moved)
    world = obj.matrix_world.copy()
    obj.location = (1, 2, 3)
    assert np.array_equal(obj.matrix_world.a, world.a)
    during = scene_records.fingerprint(scene)
    assert during != before and scene_records.fingerprint(scene) == during


def dense(monkeypatch, scene, budget):
    """The scene with a skinned grid in it that is past ``budget``."""
    monkeypatch.setattr(scene_records, "_WHOLE_MESH_VERTICES", budget)
    monkeypatch.setattr(scene_records, "_WHOLE_WEIGHTS", budget)
    return scene.objects.get("Skin")


def mesh_edits(skin):
    mesh = skin.data

    def layer(name, index, value):
        return lambda: mesh.layers[name][2].__setitem__(index, value)
    return {
        "vertex": lambda: mesh.points.__setitem__((700, 2), 5.0), "material": layer("material_index", 3, 1),
        "normals": mesh.flip_normals, "uv": layer("UVMap", (9, 0), 0.5), "colour": layer("Col", (7, 1), 0.5),
        "sharp edge": layer("sharp_edge", 5, True), "shape key": lambda: mesh.shape_keys.key_blocks[1].points.points.__setitem__((4, 1), 2.0),
        "weight": lambda: mesh.weights.__setitem__(701, [(0, 0.25)]),
    }


@pytest.fixture
def skinned(scene):
    points = np.random.default_rng(1).random((1500, 3))
    skin = scene.add(fakes.Object("Skin", fakes.Mesh(points, [(i, i + 1, i + 2) for i in range(1498)])))
    corners = 1498 * 3
    skin.data.layers = {
        "material_index": ("INT", "value", np.zeros(1498, int)), "sharp_edge": ("BOOLEAN", "value", np.zeros(corners, bool)),
        "UVMap": ("FLOAT2", "vector", np.zeros((corners, 2))), "Col": ("BYTE_COLOR", "color", np.zeros((corners, 4))),
    }
    skin.data.weights = {i: [(0, 0.5)] for i in range(1500)}
    keys = [SimpleNamespace(name=name, value=0.0, mute=False, points=ShapeKey(points)) for name in ("Basis", "Up")]
    skin.data.shape_keys = SimpleNamespace(key_blocks=keys, animation_data=None)
    skin.vertex_groups, skin.parent_type = [SimpleNamespace(name="Bone")], "ARMATURE"
    return scene


class ShapeKey:
    def __init__(self, points):
        self.points = points.copy()

    def __len__(self):
        return len(self.points)

    def foreach_get(self, _name, out):
        out[:] = self.points.reshape(-1)


MESH_EDITS = ("vertex", "material", "normals", "uv", "colour", "sharp edge", "shape key", "weight")


@pytest.mark.parametrize("name", MESH_EDITS)
def test_one_small_edit_in_a_mesh(skinned, name):
    skin = skinned.objects.get("Skin")
    assert set(mesh_edits(skin)) == set(MESH_EDITS)
    before = scene_records.fingerprint(skinned)
    mesh_edits(skin)[name]()
    assert scene_records.fingerprint(skinned) != before


def test_a_selection_and_an_empty_attribute_are_no_edit(skinned):
    mesh = skinned.objects.get("Skin").data
    before = scene_records.fingerprint(skinned)
    mesh.selected = True
    del mesh.layers["material_index"], mesh.layers["sharp_edge"]  # Blender makes them on first use, all 0
    assert scene_records.fingerprint(skinned) == before


@pytest.mark.parametrize("name", MESH_EDITS)
def test_what_is_still_seen_in_a_level_too_large_to_read(skinned, monkeypatch, name):
    """The guide names what is not."""
    skin = dense(monkeypatch, skinned, 1000)
    before = scene_records.fingerprint(skinned)
    mesh_edits(skin)[name]()
    assert (scene_records.fingerprint(skinned) != before) == (name in ("vertex", "material"))


def test_a_small_rig_after_one_that_used_up_the_budget(skinned, monkeypatch):
    big = dense(monkeypatch, skinned, 1505)
    small = skinned.add(fakes.Object("Tail", fakes.box_mesh((0, 0, 0), (1, 1, 1))))  # read by name: after Skin
    small.vertex_groups, small.parent_type = big.vertex_groups, "ARMATURE"
    small.data.weights = {i: [(0, 0.5)] for i in range(8)}
    before = scene_records.fingerprint(skinned)
    small.data.weights[3] = [(0, 0.1)]
    assert scene_records.fingerprint(skinned) != before


@pytest.mark.parametrize("layers, name", [("uv_layers", "active_render_index"), ("color_attributes", "render_color_index")])
def test_the_layer_a_material_takes_when_it_names_none(skinned, monkeypatch, layers, name):
    chosen = SimpleNamespace(**{name: 0})
    setattr(dense(monkeypatch, skinned, 1000).data, layers, chosen)  # seen in a large level too
    before = scene_records.fingerprint(skinned)
    setattr(chosen, name, 1)
    assert scene_records.fingerprint(skinned) != before


def rna(identifier, *properties):
    names = [SimpleNamespace(identifier=p, type=t, is_readonly=False, array_length=n) for p, t, n in properties]
    return SimpleNamespace(identifier=identifier, properties=names)


class Points(list):
    def foreach_get(self, name, out):
        out[:] = np.asarray([getattr(item, name) for item in self], dtype=float).reshape(-1)


@pytest.fixture
def bent(scene, monkeypatch):
    """The car bent by a curve, and a rig with a constraint on that curve."""
    monkeypatch.setattr(fakes.Object, "bl_rna", rna("Object"), raising=False)
    point = rna("SplinePoint", ("co", "FLOAT", 4), ("tilt", "FLOAT", 0))
    points = Points(SimpleNamespace(co=[i, 0, 0, 1], tilt=0.0, bl_rna=point) for i in range(3))
    data = SimpleNamespace(name="Path", owners=set(), splines=[SimpleNamespace(points=points)], resolution_u=12,
                           bl_rna=rna("Curve", ("resolution_u", "INT", 0)))
    path = fakes.Object("Path", data, "CURVE")
    path.hidden = True
    scene.add(path)
    bend = SimpleNamespace(type="CURVE", object=path, bl_rna=rna("CurveModifier", ("object", "POINTER", 0)))
    scene.objects.get("Car").modifiers.append(bend)
    follow = SimpleNamespace(type="COPY_LOCATION", target=None, influence=1.0, bl_rna=rna("Copy", ("influence", "FLOAT", 0)))
    unit = fakes.Matrix.Identity(4)
    bone = SimpleNamespace(name="Root", parent=None, matrix_basis=unit, bone=SimpleNamespace(matrix_local=unit), constraints=[follow])
    rig = scene.add(fakes.Object("Rig", SimpleNamespace(name="Rig", owners=set(), pose_position="POSE"), "ARMATURE"))
    rig.pose = SimpleNamespace(bones=[bone])
    return SimpleNamespace(scene=scene, points=points, path=path, follow=follow, rig=rig)


@pytest.mark.parametrize("edit", [
    lambda on: on.points[1].co.__setitem__(2, 4.0), lambda on: setattr(on.points[2], "tilt", 0.5),
    lambda on: setattr(on.path.data, "resolution_u", 3), lambda on: setattr(on.follow, "influence", 0.5),
    lambda on: setattr(on.follow, "target", on.path), lambda on: setattr(on.rig.data, "pose_position", "REST"),
], ids=["curve point", "curve tilt", "curve setting", "bone constraint", "its target", "rest position"])
def test_what_shapes_a_mesh_from_outside(bent, edit):
    before = scene_records.fingerprint(bent.scene)
    assert scene_records.fingerprint(bent.scene) == before
    edit(bent)
    assert scene_records.fingerprint(bent.scene) != before
