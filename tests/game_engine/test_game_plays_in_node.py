# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The two halves of the contract against each other: a scene set up and
turned into a manifest by the client's Python, played by the engine's own
JavaScript in Node. Skipped where the engine's packages are not installed."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import game_fakes as fakes
import numpy as np
import pytest
from test_game_vehicle_setup import BIKE, LORRY, add_bike, add_parts

from mixar.modules.game_engine.core import agent_api, build, scene_records
from mixar.modules.game_engine.core.game_scripts import file_name
from mixar.modules.game_engine.core.manifest import build_manifest

RUNTIME = Path(__file__).parents[2] / "game_runtime"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE or not (RUNTIME / "node_modules" / "three").is_dir(),
                                reason="needs Node and `npm ci` in game_runtime")
# Blender axes to glTF axes, as the exporter turns every matrix and vertex.
TURN = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1.0]])


def as_gltf(scene):
    """What the exporter would write: local matrices and vertices, parents first."""
    out, queue = [], [o for o in scene.objects if o.parent is None]
    while queue:
        obj = queue.pop(0)
        queue += obj.children
        if obj.type != 'MESH' and not obj.children:
            continue  # a marker is not in the file
        above = np.linalg.inv(obj.parent.matrix_world.a) if obj.parent else np.eye(4)
        mesh = obj.data
        out.append({
            "name": obj.name, "parent": obj.parent.name if obj.parent else None,
            "matrix": (TURN @ above @ obj.matrix_world.a @ TURN.T).reshape(-1).tolist(),
            "vertices": (mesh.points @ TURN[:3, :3].T).reshape(-1).tolist() if mesh else [],
            "indices": mesh.loop_triangles.arrays["vertices"].reshape(-1).tolist() if mesh else [],
        })
    return out


def blender(gltf):
    """A position back in Blender's axes: what the author of the scene sees."""
    x, y, z = gltf
    return np.array([x, -z, y])


def play(scene, tmp_path, seconds=3.0, watch=(), clips=(), **controls):
    """Drive for ``seconds``. ``watch``: entities to report on, as ``result
    ["watched"][name] = [before, after]``, each ``{at, active}`` or None."""
    checked = agent_api.validate_game()
    assert checked["errors"] == [], checked
    snapshot, nodes = scene_records.read(scene), as_gltf(scene)
    manifest, errors, _ = build_manifest(snapshot["document"], snapshot["records"], {n["name"] for n in nodes},
                                         parents=snapshot["parents"])
    assert errors == []
    scripts = build.shipped_scripts(manifest, snapshot["document"]["scripts"])
    path = tmp_path / "input.json"
    path.write_text(json.dumps({"manifest": manifest, "nodes": nodes, "clips": list(clips), "watch": list(watch),
                                "scripts": {file_name(name): source for name, source in scripts.items()},
                                "drive": {"seconds": seconds, "set": controls or {"throttle": 1}}}))
    done = subprocess.run([NODE, str(Path(__file__).with_name("play_build.mjs")), str(RUNTIME), str(path)],
                          capture_output=True, text=True, timeout=120, env={**os.environ, "NODE_NO_WARNINGS": "1"})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["errors"] == [] and result["warnings"] == [], result
    result["start"], result["end"] = blender(result["start"]), blender(result["end"])
    result["moved"] = result["end"] - result["start"]
    for seen in result["watched"].values():
        for state in seen:
            if state is not None:
                state["at"] = blender(state["at"])
    return result


@pytest.fixture
def scene(monkeypatch):
    scene = fakes.Scene()
    fakes.install(monkeypatch, scene)
    fakes.add_ground(scene, 400)
    return scene


def one_piece(scene):
    pieces = [(fakes.body_mesh(), (0, 0, 0)), *((fakes.wheel_mesh(), p) for p in fakes.WHEELS.values())]
    return scene.add(fakes.Object("Car", fakes.joined(pieces)))


def no_wheels(scene):
    return scene.add(fakes.Object("Car", fakes.box_mesh((-0.9, -2.1, 0.0), (0.9, 2.1, 1.3))))


@pytest.mark.parametrize("make, method", [(fakes.add_car, "children"), (one_piece, "split"), (no_wheels, "virtual")])
def test_every_kind_of_car_drives_nose_first(scene, tmp_path, make, method):
    make(scene)
    assert agent_api.setup_vehicle("Car")["method"] == method
    agent_api.setup_world()
    result = play(scene, tmp_path)
    assert result["moved"][1] < -8 and abs(result["moved"][0]) < 1.5, result  # the nose is at -Y
    assert result["up"] > 0.98 and abs(result["moved"][2]) < 0.2


def test_every_wheel_of_a_lorry_turns(scene, tmp_path):
    names = ["Wheel_FL", "Wheel_FR", "Wheel_ML", "Wheel_MR", "Wheel_RL", "Wheel_RR"]
    fakes.add_lorry(scene, names)
    assert agent_api.setup_vehicle("Lorry")["warnings"] == []
    agent_api.setup_world()
    result = play(scene, tmp_path, seconds=1.03)
    assert result["moved"][1] < -1 and result["up"] > 0.98
    assert all(result["turned"][name] > 0.1 for name in names), result["turned"]
    assert result["turned"]["Lorry"] < 0.1


@pytest.mark.parametrize("wheels", [
    {"Wheel_Front": (0, -0.7, 0.33), "Wheel_Rear": (0, 0.7, 0.33)},
    {"Wheel_Front": (0, -0.9, 0.33), "Wheel_L": (0.5, 0.7, 0.33), "Wheel_R": (-0.5, 0.7, 0.33)},
])
def test_bikes_and_three_wheelers_drive_on_their_own_wheels(scene, tmp_path, wheels):
    add_bike(scene, wheels)
    agent_api.setup_vehicle("Bike")
    agent_api.setup_world()
    result = play(scene, tmp_path, seconds=1.03)
    assert result["moved"][1] < -1 and result["up"] > 0.98
    assert all(result["turned"][name] > 0.1 for name in wheels), result["turned"]


@pytest.mark.parametrize("places", [list(fakes.WHEELS.values()), LORRY, BIKE], ids=["car", "lorry", "bike"])
def test_every_part_of_every_wheel_turns(scene, tmp_path, places):
    """Tyre, rim and hub beside each other: Python hangs them together, and the
    engine must count them as Python did."""
    half = (0.2, 0.8, 1.1) if places is BIKE else (0.9, 2.1, 1.4)
    parts = add_parts(scene, scene.add(fakes.Object("Truck", fakes.box_mesh((-half[0], -half[1], 0.35), half))), places)
    assert agent_api.setup_vehicle("Truck")["wheel_count"] == len(places)
    agent_api.setup_world()
    result = play(scene, tmp_path, seconds=1.03)
    assert result["moved"][1] < -1 and result["up"] > 0.98 and abs(result["start"][2]) < 0.06
    assert all(result["turned"][name] > 0.1 for name in parts if name.startswith("Tyre")), result["turned"]
    assert all(obj.parent.name.startswith("Tyre") for name, obj in parts.items() if not name.startswith("Tyre"))


def test_a_body_below_its_wheels_does_not_hold_the_car(scene, tmp_path):
    """What the advice of ``setup_vehicle`` says of it."""
    ran = {}
    for low in (0.3, -0.1):
        scene.objects[:] = [o for o in scene.objects if not o.name.lower().startswith(("car", "wheel"))]
        car = scene.add(fakes.Object("Car", fakes.box_mesh((-0.9, -2.1, low), (0.9, 2.1, 1.4))))
        for corner, place in fakes.WHEELS.items():
            scene.add(fakes.Object(f"wheel_{corner}", fakes.wheel_mesh(), location=place, parent=car))
        warnings = agent_api.setup_vehicle("Car")["warnings"]
        assert any("drawn inside the ground" in line for line in warnings) == (low < 0)
        agent_api.setup_world()
        ran[low] = play(scene, tmp_path)["moved"][1]
    assert ran[0.3] < -12 and ran[-0.1] == pytest.approx(ran[0.3], abs=0.5), ran


@pytest.mark.parametrize("make", [fakes.add_car, one_piece, no_wheels])
def test_a_car_stands_on_the_ground_and_fits_under_its_roof(scene, tmp_path, make):
    """The collision body is the car's own: it stands where it was put, does
    not float, and passes under a beam 20 cm above its roof but not under one
    through its windscreen."""
    make(scene)
    agent_api.setup_vehicle("Car")
    for low, passes in ((1.6, True), (1.0, False)):
        scene.objects[:] = [o for o in scene.objects if o.name != "Beam"]
        scene.add(fakes.Object("Beam", fakes.box_mesh((-3, -8, low), (3, -7, low + 1))))
        agent_api.setup_world()
        result = play(scene, tmp_path)
        assert abs(result["start"][2]) < 0.06, result["start"]
        assert (result["end"][1] < -12) == passes, (low, result["end"])


def test_a_car_built_along_x_and_parked_at_an_angle(scene, tmp_path):
    car = fakes.add_car(scene)
    quarter = fakes.Matrix(np.array([[0, -1, 0, 0], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1.0]]))
    car.data.transform(quarter)  # its nose is at +X in its own space now
    for wheel in car.children:
        wheel.matrix_basis = quarter @ wheel.matrix_basis
    assert agent_api.setup_vehicle("Car", front="+X")["warnings"] == []
    angle = np.radians(30)
    turned = np.eye(4)
    turned[:2, :2] = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
    turned[:3, 3] = (10, 10, 0)
    car.matrix_basis = fakes.Matrix(turned)
    agent_api.setup_world()
    result = play(scene, tmp_path)
    heading = result["moved"][:2] / np.linalg.norm(result["moved"][:2])
    assert np.linalg.norm(result["moved"]) > 8 and heading == pytest.approx([np.cos(angle), np.sin(angle)], abs=0.12)


def test_steering_left_goes_to_the_drivers_left(scene, tmp_path):
    fakes.add_car(scene)
    agent_api.setup_vehicle("Car")
    agent_api.setup_world()
    assert play(scene, tmp_path, throttle=0.6, steer=1)["moved"][0] > 1  # facing -Y, +X is on the left


def test_markers_stand_where_they_were_put(scene, tmp_path):
    fakes.add_car(scene)
    agent_api.setup_vehicle("Car")
    agent_api.setup_world()
    agent_api.add_marker("collectible", "Coin", [0, -12, 0.6], value=5)
    agent_api.add_marker("collectible", "Beside", [9, -12, 0.6])
    agent_api.add_marker("goal", "Finish", [0, -25, 2])
    agent_api.configure_game({"rules": {"mode": "reach_goal"}})
    result = play(scene, tmp_path, seconds=6)
    assert ["collected", "Coin"] in result["events"] and ["collected", "Beside"] not in result["events"]
    assert result["vars"]["score"] == 5 and result["state"] == "won"


def test_flat_volumes_work_and_stay_turned(scene, tmp_path):
    """A pad drawn on the road, and an Empty its author scaled to 0 in depth."""
    fakes.add_car(scene)
    agent_api.setup_vehicle("Car")
    agent_api.setup_world()
    agent_api.add_marker("trigger", "Pad", [0, -9, 0.05], size=[4, 2, 0])
    for name, turn in (("Along", 90), ("Across", 0)):  # both centred beside the road; only one of them crosses it
        agent_api.add_marker("trigger", name, [4, -14, 1], size=[12, 1, 4], rotation=turn)
        gate = scene.objects.get(name)
        gate.scale = (12, 0, 4)
    events = play(scene, tmp_path)["events"]
    seen = [name for kind, name in events if kind == "trigger_enter"]
    assert "Pad" in seen and "Across" in seen and "Along" not in seen


def test_a_turned_volume_is_as_wide_as_it_looks(scene, tmp_path):
    """12 m wide along X, turned a quarter: now it is 12 m long along Y."""
    fakes.add_car(scene)
    agent_api.setup_vehicle("Car")
    agent_api.setup_world()
    agent_api.add_marker("checkpoint", "Gate", [5, -12, 1], size=[12, 2, 4], rotation=90)  # clear of the road
    agent_api.add_marker("checkpoint", "Next", [5, -12, 1], size=[12, 2, 4])  # across it
    events = play(scene, tmp_path)["events"]
    assert ["checkpoint", "Next"] in events and ["checkpoint", "Gate"] not in events
