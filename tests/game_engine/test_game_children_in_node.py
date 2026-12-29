# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What hangs from what, played: a marker goes where its parent goes, whatever
moves it, is switched off and destroyed with it, and a volume is where and as
large as the Empty is drawn."""

import game_fakes as fakes
import numpy as np
import pytest
from test_game_plays_in_node import play, scene  # noqa: F401 - a fixture
from test_game_plays_in_node import pytestmark as in_node

from mixar.modules.game_engine.core import agent_api

pytestmark = in_node

RAFT = """import { Behaviour } from 'mixar';
export default class Raft extends Behaviour {
  update(dt) { this.object3d.position.x += 2 * dt; }
}"""

# On the hero, so that nothing about the raft itself changes.
SWITCH = """import { Behaviour } from 'mixar';
export default class Switch extends Behaviour {
  fixedUpdate() { if (this.game.time.elapsed > 1.5) this.game.entities.get('Raft')?.END; }
}"""


def basis(location=(0, 0, 0), degrees=0.0, scale=(1, 1, 1)):
    angle, m = np.radians(degrees), np.eye(4)
    m[:2, :2] = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
    m[:3, :3] = m[:3, :3] * np.array(scale, float)
    m[:3, 3] = location
    return fakes.Matrix(m)


def hero(scene, at=(0, 0, 0)):
    return scene.add(fakes.Object("Hero", fakes.box_mesh((-0.3, -0.2, 0), (0.3, 0.2, 1.8)), location=at))


def block(scene, name, matrix):
    obj = scene.add(fakes.Object(name, fakes.box_mesh((-1, -1, 0), (1, 1, 1))))
    obj.matrix_basis = matrix
    return obj


def flag(scene, parent, at=(0.5, 0.25, 2), name="Flag", component="trigger"):
    """A trigger on an Empty under ``parent``, ``at`` in the parent's space."""
    empty = scene.add(fakes.Object(name, location=at, parent=parent))
    assert agent_api.set_entities([{"object": name, "components": {component: {}}}])["ok"]
    scene.update()
    return empty.matrix_world.a[:3, 3].copy()


# What moves the parent. Each returns (parent, controls, clips, how far it must have come).
def _vehicle(scene):
    fakes.add_car(scene)
    agent_api.setup_vehicle("Car")
    return scene.objects.get("Car"), {"throttle": 1}, (), 8


def _character(scene):
    hero(scene)
    agent_api.setup_character("Hero")
    return scene.objects.get("Hero"), {"move_y": 1}, (), 5


def _with_player(scene):
    hero(scene, (0, 30, 0))
    agent_api.setup_character("Hero")
    # Turned, and scaled unevenly: the frame a marker's place has to survive.
    return block(scene, "Raft", basis((8, 0, 1), 35, (2, 0.5, 1.5)))


def _mover(scene):
    raft = _with_player(scene)
    agent_api.set_entities([{"object": "Raft", "components": {"mover": {"to": [20, 0, 0], "speed": 2, "mode": "once"}}}])
    return raft, {}, (), 5


def _script(scene):
    raft = _with_player(scene)
    agent_api.write_script("raft", RAFT)
    agent_api.set_entities([{"object": "Raft", "components": {"script": {"files": [{"src": "script_raft.js"}]}}}])
    return raft, {}, (), 5


def _animation(scene):
    raft = _with_player(scene)
    agent_api.set_entities([{"object": "Raft", "components": {"animation": {"clip": "Drift", "loop": False}}}])
    # In glTF space, from where it stands.
    return raft, {}, [{"name": "Drift", "node": "Raft", "times": [0, 10], "positions": [8, 1, 0, 28, 1, 0]}], 5


def _static(scene):
    rock = _with_player(scene)
    agent_api.set_entities([{"object": "Raft", "components": {"body": {"type": "static"}}}])
    return rock, {}, (), 0


@pytest.mark.parametrize("make", [_vehicle, _character, _mover, _script, _animation, _static])
def test_a_marker_goes_where_its_parent_goes(scene, tmp_path, make):  # noqa: F811
    parent, controls, clips, least = make(scene)
    agent_api.setup_world()
    drawn = flag(scene, parent)
    standing = parent.matrix_world.a[:3, 3].copy()
    result = play(scene, tmp_path, watch=[parent.name, "Flag"], clips=clips, **(controls or {"throttle": 0}))
    (above0, above1), (flag0, flag1) = result["watched"][parent.name], result["watched"]["Flag"]
    moved = above1["at"] - above0["at"]
    assert np.linalg.norm(moved) >= least if least else np.linalg.norm(moved) < 1e-6
    # Where Blender draws it, seen from its parent; the parent may have settled or set off already.
    if make not in (_vehicle, _character):
        assert flag0["at"] - above0["at"] == pytest.approx(drawn - standing, abs=1e-3)
    else:
        assert flag0["at"] - above0["at"] == pytest.approx(drawn - standing, abs=0.06)
    assert flag1["at"] - flag0["at"] == pytest.approx(moved, abs=0.35 if make is _vehicle else 1e-3)


@pytest.mark.parametrize("how", ["setActive(false)", "destroy()"])
@pytest.mark.parametrize("make", [_mover, _static])
def test_a_marker_ends_with_its_parent(scene, tmp_path, make, how):  # noqa: F811
    parent, _controls, _clips, _least = make(scene)
    agent_api.setup_world()
    flag(scene, parent, component="hazard")
    flag(scene, scene.objects.get("Flag"), name="Tip")  # and what hangs from the marker
    flag(scene, None, at=(30, 30, 1), name="Free")
    agent_api.write_script("switch", SWITCH.replace("END", how))
    agent_api.set_entities([{"object": "Hero", "components": {"script": {"files": [{"src": "script_switch.js"}]}}}])
    watched = play(scene, tmp_path, watch=["Flag", "Tip", "Free"], throttle=0)["watched"]
    for name in ("Flag", "Tip"):
        before, after = watched[name]
        assert before["active"] and (after is None or not after["active"]), name
    assert watched["Free"][1]["active"]


def test_a_marker_acts_on_its_parent(scene, tmp_path):  # noqa: F811
    """The teeth of a saw take the saw away: ``"parent"`` is the entity Python writes as the parent."""
    raft = _with_player(scene)
    raft.matrix_basis = basis((0, 20, 0))
    agent_api.set_entities([{"object": "Raft", "components": {"body": {"collider": "none"}}}])
    agent_api.setup_world()
    flag(scene, raft, at=(0, 0, 1))
    agent_api.set_entities([{"object": "Flag", "components": {"trigger": {"on_enter": [{"do": "destroy", "target": "parent"}]}}}])
    watched = play(scene, tmp_path, seconds=4, watch=["Raft", "Flag", "Hero"], move_y=1)["watched"]
    assert watched["Raft"][0]["active"] and watched["Raft"][1] is None and watched["Flag"][1] is None
    assert watched["Hero"][1]["at"][1] < 19


def test_a_marker_under_a_mirrored_parent_stands_where_it_is_drawn(scene, tmp_path):  # noqa: F811
    _with_player(scene)
    mirror = block(scene, "Mirror", basis((-9, 2, 0), 20, (-1, 1, 1)))
    agent_api.setup_world()
    drawn = flag(scene, mirror)
    assert play(scene, tmp_path, watch=["Flag"], throttle=0)["watched"]["Flag"][0]["at"] == pytest.approx(drawn, abs=1e-3)


@pytest.mark.parametrize("across, entered", [(2.0, True), (4.5, False)])
@pytest.mark.parametrize("parented", [False, True])
def test_a_trigger_on_an_empty_is_as_large_as_it_is_drawn(scene, tmp_path, across, entered, parented):  # noqa: F811
    """6 m wide, so the hero 2 m off its middle walks through and one 4.5 m off does not."""
    hero(scene, (across, 0, 0))
    agent_api.setup_character("Hero")
    zone = scene.add(fakes.Object("Zone"))
    zone.empty_display_type, zone.empty_display_size = "CUBE", 0.5
    zone.matrix_basis = basis((0, -6, 1), 0, (6, 6, 2))
    if parented:  # under a rock three times its size, drawn at the same place
        rock = block(scene, "Rock", basis((40, 40, 0), 0, (3, 3, 3)))
        scene.update()
        zone.parent, zone.matrix_parent_inverse = rock, rock.matrix_world.inverted()
    agent_api.set_entities([{"object": "Zone", "components": {"trigger": {}}}])
    agent_api.setup_world()
    events = play(scene, tmp_path, move_y=1)["events"]
    assert (["trigger_enter", "Zone"] in events) is entered, events


@pytest.mark.parametrize("kind, corner_hits", [("CUBE", True), ("SPHERE", False), ("PLAIN_AXES", True)])
def test_a_ball_shaped_empty_is_a_ball(scene, tmp_path, kind, corner_hits):  # noqa: F811
    """The corner of the 6 m box around it is no part of a 3 m ball."""
    hero(scene, (2.7, -3.2, 0))  # walks -Y along the edge, from beside the middle to past the corner
    agent_api.setup_character("Hero")
    zone = scene.add(fakes.Object("Zone", location=(0, -6.6, 0.9)))
    zone.empty_display_type, zone.empty_display_size = kind, 3.0
    agent_api.set_entities([{"object": "Zone", "components": {"trigger": {"once": True}}}])
    agent_api.setup_world()
    events = play(scene, tmp_path, seconds=0.35, move_y=1)["events"]
    assert (["trigger_enter", "Zone"] in events) is corner_hits, events
