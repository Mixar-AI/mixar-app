# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``setup_character`` on models of every scale, and what the player stands on."""

from types import SimpleNamespace

import game_fakes as fakes
import numpy as np
import pytest
from test_game_plays_in_node import play, scene  # noqa: F401 - a fixture
from test_game_plays_in_node import pytestmark as in_node

from mixar.modules.game_engine.core import agent_api
from mixar.modules.game_engine.core.entities import read_entity

SCALES = [(1, 1, 1), (0.01, 0.01, 0.01), (1, 1, 1.2), (2, 0.5, 1.5)]


def hero(scene, scale=(1, 1, 1), tilt=0.0):
    """1.8 m tall whatever its ``scale``; ``tilt`` is how an importer stood it up."""
    a = np.radians(tilt)
    frame = np.eye(4)
    frame[1:3, 1:3] = [[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]
    frame[:3, :3] = frame[:3, :3] * np.array(scale, float)
    obj = scene.add(fakes.Object("Hero", fakes.box_mesh((-0.3, -0.2, 0), (0.3, 0.2, 1.8))))
    obj.data.transform(fakes.Matrix(np.linalg.inv(frame)))
    obj.matrix_basis = fakes.Matrix(frame)
    scene.update()
    return obj


def ready():
    agent_api.setup_world()
    checked = agent_api.validate_game()
    return checked["errors"], checked["warnings"]


@pytest.mark.parametrize("scale", SCALES)
def test_a_scale_is_applied(scene, scale):  # noqa: F811
    obj = hero(scene, scale)
    result = agent_api.setup_character("Hero")
    assert result["ok"] and result["warnings"] == [] and result["height"] == pytest.approx(1.8, abs=1e-3)
    assert obj.matrix_world.a == pytest.approx(np.eye(4), abs=1e-6)
    assert obj.data.points.max(0)[2] == pytest.approx(1.8)
    assert ready() == ([], [])


@pytest.mark.parametrize("scale", SCALES)
def test_a_scale_that_cannot_be_applied_is_no_problem(scene, scale):  # noqa: F811
    """An animated object, or a rig: the engine moves it whole."""
    obj = hero(scene, scale)
    obj.constraints.append(SimpleNamespace(type="LIMIT_ROTATION"))
    result = agent_api.setup_character("Hero")
    assert result["ok"] and result["warnings"] == [] and result["height"] == pytest.approx(1.8, abs=1e-3)
    assert ready() == ([], [])


@in_node
@pytest.mark.parametrize("blocked", [False, True])
@pytest.mark.parametrize("scale, tilt", [((0.01, 0.01, 0.01), 0), ((1, 1, 1.2), 0), ((0.01, 0.01, 0.01), 90)])
def test_it_walks_whatever_its_scale(scene, tmp_path, scale, tilt, blocked):  # noqa: F811
    obj = hero(scene, scale, tilt)
    if blocked:
        obj.constraints.append(SimpleNamespace(type="LIMIT_ROTATION"))
    assert agent_api.setup_character("Hero")["height"] == pytest.approx(1.8, abs=1e-3)
    agent_api.setup_world()
    result = play(scene, tmp_path, move_y=1)
    assert result["moved"][1] < -8 and abs(result["start"][2]) < 0.02 and abs(result["moved"][2]) < 0.02


@pytest.mark.parametrize("lift", [0.0, 1e-7, -1e-7, 1e-4, -1e-4, 5e-4])
@pytest.mark.parametrize("first", [True, False])
def test_flat_feet_on_a_flat_floor(monkeypatch, lift, first):
    """The soles and the floor are one height: the floor still counts."""
    scene = fakes.Scene()
    fakes.install(monkeypatch, scene)
    for make in ((hero, fakes.add_ground) if first else (fakes.add_ground, hero)):
        make(scene)
    scene.objects.get("Hero").matrix_basis = fakes.Matrix.Translation((0.1, 0.2, lift))
    agent_api.setup_character("Hero")
    assert ready() == ([], [])


def test_no_floor_a_hidden_floor_and_a_floor_that_is_not_solid(monkeypatch):
    scene = fakes.Scene()
    fakes.install(monkeypatch, scene)
    hero(scene)
    agent_api.setup_character("Hero")
    assert "nothing under Hero" in ready()[0][0]
    floor = fakes.add_ground(scene)
    assert "not solid: run setup_world" in agent_api.validate_game()["errors"][0]
    assert ready()[0] == []
    floor.hidden = True
    assert "nothing under Hero" in agent_api.validate_game()["errors"][0]


def test_a_hidden_player_is_not_built(scene):  # noqa: F811
    obj = hero(scene)
    agent_api.setup_character("Hero")
    agent_api.setup_world()
    obj.hidden = True
    assert "The player Hero is hidden" in agent_api.validate_game()["errors"][0]


def test_a_wrong_option_is_refused_before_anything_changes(scene):  # noqa: F811
    obj = hero(scene, (1, 1, 1.2))
    result = agent_api.setup_character("Hero", speed="fast")
    assert result["ok"] is False and "speed should be a number" in result["error"]
    assert read_entity(obj)["components"] == {} and obj.matrix_world.a[2, 2] == pytest.approx(1.2)
