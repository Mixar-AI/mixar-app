# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``setup_vehicle`` on a stand-in scene: every way a car model can arrive."""

import re
from types import SimpleNamespace

import game_fakes as fakes
import numpy as np
import pytest

from mixar.modules.game_engine.core import agent_api, wheel_geometry
from mixar.modules.game_engine.core.document import read_document
from mixar.modules.game_engine.core.entities import read_entity


@pytest.fixture
def scene(monkeypatch):
    scene = fakes.Scene()
    fakes.install(monkeypatch, scene)
    fakes.add_ground(scene)
    return scene


def check_wheels(scene, result, where=(0, 0, 0)):
    """Each corner names an object under the car, standing where it stood, with
    its origin on its own axle."""
    scene.update()
    for corner, name in result["wheels"].items():
        wheel = scene.objects.get(name)
        points = fakes.world_points(wheel)
        centre = (points.min(0) + points.max(0)) / 2
        assert centre == pytest.approx(np.array(fakes.WHEELS[corner]) + where, abs=1e-6), corner
        assert wheel.matrix_world.a[:3, 3] == pytest.approx(centre, abs=1e-6), corner
        above = wheel.parent
        while above is not None and above.name != result["object"]:
            above = above.parent
        assert above is not None


def test_child_wheels(scene):
    car = fakes.add_car(scene, location=(5, 3, 0))
    result = agent_api.setup_vehicle("Car")
    assert result["ok"], result
    assert (result["method"], result["warnings"]) == ("children", [])
    assert result["wheels"] == {"fl": "Wheel.FL", "fr": "Wheel.FR", "rl": "Wheel.RL", "rr": "Wheel.RR"}
    check_wheels(scene, result, (5, 3, 0))
    vehicle = read_entity(car)["components"]["vehicle"]
    assert vehicle["forward"] == "+z" and "wheel_data" not in vehicle and vehicle["controls"] == "player"
    # The engine measures a car whose wheels it can see; what it will find is in the answer.
    assert "size" not in vehicle and result["size"] == {"width": 1.8, "height": 1.4, "length": 4.2}
    assert result["wheel_radius"] == pytest.approx(0.33, abs=0.01)
    assert read_document(scene)["player"] == "Car" and read_entity(car)["tags"] == ["player"]


def test_unnamed_child_wheels_are_found_by_shape(scene):
    fakes.add_car(scene, names="Cylinder.{}")
    result = agent_api.setup_vehicle("Car")
    assert result["method"] == "children"
    check_wheels(scene, result)


def test_wheels_whose_origins_are_at_the_car(scene):
    """Applied transforms: the wheel's vertices are away from its origin."""
    car = scene.add(fakes.Object("Car", fakes.body_mesh()))
    for corner, place in fakes.WHEELS.items():
        scene.add(fakes.Object(f"wheel_{corner}", fakes.joined([(fakes.wheel_mesh(), place)]), parent=car))
    result = agent_api.setup_vehicle("Car")
    check_wheels(scene, result)
    # Running it again changes nothing.
    again = agent_api.setup_vehicle("Car")
    assert again["wheels"] == result["wheels"] and again["method"] == "children"
    check_wheels(scene, again)


@pytest.mark.parametrize("given", [None, {"fl": "Wheel.FL", "fr": "Wheel.FR", "rl": "Wheel.RL", "rr": "Wheel.RR"}])
def test_loose_wheels_are_parented_where_they_stand(scene, given):
    fakes.add_car(scene, parented=False, location=(-4, 9, 0))
    result = agent_api.setup_vehicle("Car", wheels=given)
    assert result["method"] == ("given" if given else "attached")
    check_wheels(scene, result, (-4, 9, 0))


def test_a_one_piece_car_is_cut(scene):
    pieces = [(fakes.body_mesh(), (0, 0, 0)), *((fakes.wheel_mesh(), p) for p in fakes.WHEELS.values()),
              *((fakes.wheel_mesh(0.2, 0.18), p) for p in fakes.WHEELS.values())]
    mesh = fakes.joined(pieces)
    before = len(mesh.points)
    car = scene.add(fakes.Object("Car", mesh, location=(2, 0, 0)))
    result = agent_api.setup_vehicle("Car")
    assert result["method"] == "split", result
    check_wheels(scene, result, (2, 0, 0))
    wheels = [scene.objects.get(name) for name in result["wheels"].values()]
    assert len(car.data.points) == 8 and sum(len(w.data.points) for w in wheels) == before - 8
    assert all(read_entity(w)["components"] == {} for w in wheels)
    assert agent_api.setup_vehicle("Car")["method"] == "children"


def test_a_car_with_no_wheels_gets_virtual_ones(scene):
    scene.add(fakes.Object("Car", fakes.box_mesh((-0.9, -2.1, 0.0), (0.9, 2.1, 1.4))))
    result = agent_api.setup_vehicle("Car")
    assert result["method"] == "virtual" and result["wheels"] is None
    data = result["component"]["wheel_data"]
    assert [w["front"] for w in data] == [True, True, False, False]
    assert data[0]["x"] > 0 and data[0]["z"] > 0 and data[0]["y"] == pytest.approx(data[0]["radius"])
    assert "will not spin" in " ".join(result["warnings"])
    # The whole car, from the ground it stands on to its roof: the engine has no wheels to measure.
    assert result["component"]["size"] == result["size"] == {"width": 1.8, "height": 1.4, "length": 4.2}


NUMBERED = [f"Wheel_{i}" for i in range(1, 7)]
CORNERED = ["Wheel_FL", "Wheel_FR", "Wheel_ML", "Wheel_MR", "Wheel_RL", "Wheel_RR"]


@pytest.mark.parametrize("names", [NUMBERED, CORNERED])
def test_a_lorry_is_left_to_the_engine(scene, names):
    lorry = fakes.add_lorry(scene, names)
    result = agent_api.setup_vehicle("Lorry")
    assert (result["wheels"], result["wheel_count"], result["warnings"]) == (None, 6, [])
    vehicle = read_entity(lorry)["components"]["vehicle"]
    assert not {"wheels", "wheel_data", "size"} & set(vehicle)
    agent_api.setup_world()
    assert agent_api.validate_game()["errors"] == []
    assert agent_api.setup_vehicle("Lorry")["wheel_count"] == 6  # and again


def test_the_advice_about_a_lorrys_wheels_ends(scene):
    """Following it once gives a car with nothing left to say."""
    fakes.add_lorry(scene, [f"Cylinder.{i:03d}" for i in range(6)])
    first = agent_api.setup_vehicle("Lorry")
    line = next(w for w in first["warnings"] if "will not turn" in w)
    assert sorted(first["wheels"].values()) == ["Cylinder.000", "Cylinder.001", "Cylinder.004", "Cylinder.005"]
    assert "will not turn: Cylinder.002, Cylinder.003." in line
    for i, name in enumerate(re.search(r"rename (.*?) to Wheel_1", line)[1].split(", "), 1):
        scene.objects.get(name).name = f"Wheel_{i}"
    again = agent_api.setup_vehicle("Lorry")
    assert (again["wheels"], again["wheel_count"], again["warnings"]) == (None, 6, [])


def test_a_one_piece_lorry_is_cut_into_all_its_wheels(scene):
    places = [(x, y, 0.33) for y in (-1.3, 0.35, 1.25) for x in (0.8, -0.8)]
    scene.add(fakes.Object("Lorry", fakes.joined([(fakes.body_mesh(), (0, 0, 0)), *((fakes.wheel_mesh(), p) for p in places)])))
    result = agent_api.setup_vehicle("Lorry")
    assert (result["method"], result["wheels"], result["wheel_count"], result["warnings"]) == ("split", None, 6, [])
    assert len([o for o in scene.objects if "wheel" in o.name]) == 6


def test_the_four_wheels_that_were_asked_for_are_used(scene):
    fakes.add_lorry(scene, CORNERED)
    given = {"fl": "Wheel_FL", "fr": "Wheel_FR", "rl": "Wheel_RL", "rr": "Wheel_RR"}
    result = agent_api.setup_vehicle("Lorry", wheels=given)
    assert result["wheels"] == given and "will not turn: Wheel_ML, Wheel_MR. Leave 'wheels' out" in result["warnings"][0]


@pytest.mark.parametrize("wheels", [
    {"Wheel_Front": (0, -0.7, 0.33), "Wheel_Rear": (0, 0.7, 0.33)},
    {"Wheel_Front": (0, -0.9, 0.33), "Wheel_L": (0.5, 0.7, 0.33), "Wheel_R": (-0.5, 0.7, 0.33)},
])
def test_bikes_and_three_wheelers_are_left_to_the_engine(scene, wheels):
    add_bike(scene, wheels)
    result = agent_api.setup_vehicle("Bike")
    assert result["ok"] and (result["wheels"], result["wheel_count"]) == (None, len(wheels)), result
    assert not {"wheels", "wheel_data", "size"} & set(result["component"])
    agent_api.setup_world()
    assert agent_api.validate_game()["errors"] == []


def add_bike(scene, wheels):
    bike = scene.add(fakes.Object("Bike", fakes.box_mesh((-0.2, -0.8, 0.35), (0.2, 0.8, 1.1))))
    for name, place in wheels.items():
        scene.add(fakes.Object(name, fakes.wheel_mesh(0.33, 0.1), location=place, parent=bike))


LORRY = [(x, y, 0.33) for y in (-1.3, 0.35, 1.25) for x in (0.8, -0.8)]
BIKE = [(0, -0.7, 0.33), (0, 0.7, 0.33)]


def add_parts(scene, parent, places, names=("Tyre_{}", "Rim_{}", "Hub_{}")):
    """Every wheel as objects of their own, side by side: a tyre, a rim in it
    and a hub that sticks out of it."""
    out = {}
    for number, (x, y, z) in enumerate(places, 1):
        side = 0.15 if x >= 0 else -0.15
        pieces = [(0.33, 0.2, x), (0.21, 0.18, x), (0.05, 0.12, x + side)]
        for name, (radius, width, across) in zip(names, pieces):
            piece = fakes.Object(name.format(number), fakes.wheel_mesh(radius, width), location=(across, y, z), parent=parent)
            out[piece.name] = scene.add(piece)
    return out


@pytest.mark.parametrize("places, wheels", [(list(fakes.WHEELS.values()), 4), (LORRY, 6), (BIKE, 2)],
                         ids=["car", "lorry", "bike"])
def test_a_tyre_its_rim_and_its_hub_are_one_wheel(scene, places, wheels):
    low = (0.2, 0.8, 1.1) if wheels == 2 else (0.9, 2.1, 1.4)
    body = scene.add(fakes.Object("Truck", fakes.box_mesh((-low[0], -low[1], 0.35), low)))
    parts = add_parts(scene, body, places)
    result = agent_api.setup_vehicle("Truck")
    assert (result["wheel_count"], result["warnings"]) == (wheels, []), result
    assert result["wheel_radius"] == pytest.approx(0.33, abs=0.005)  # the outermost part's
    assert sorted((result["wheels"] or {}).values()) == ([f"Tyre_{i}" for i in range(1, 5)] if wheels == 4 else [])
    for name, obj in parts.items():
        kind, number = name.split("_")
        assert obj.parent.name == ("Truck" if kind == "Tyre" else f"Tyre_{number}")
    again = agent_api.setup_vehicle("Truck")
    assert (again["wheel_count"], again["wheels"], again["warnings"]) == (wheels, result["wheels"], [])


def test_a_wheel_in_an_empty_and_the_group_of_them_all(scene):
    car = scene.add(fakes.Object("Car", fakes.body_mesh()))
    group = scene.add(fakes.Object("Wheels", parent=car))
    for number, place in enumerate(fakes.WHEELS.values(), 1):
        wheel = scene.add(fakes.Object(f"Wheel_{number}", parent=group, location=place))
        scene.add(fakes.Object(f"Tyre_{number}", fakes.wheel_mesh(), parent=wheel))
        scene.add(fakes.Object(f"Rim_{number}", fakes.wheel_mesh(0.2, 0.18), parent=wheel))
    result = agent_api.setup_vehicle("Car")
    assert sorted(result["wheels"].values()) == ["Wheel_1", "Wheel_2", "Wheel_3", "Wheel_4"] and result["warnings"] == []


def test_rims_do_not_stand_in_for_tyres_with_other_names(scene):
    car = scene.add(fakes.Object("Car", fakes.body_mesh()))
    add_parts(scene, car, fakes.WHEELS.values(), ("Cylinder.{}", "Rim_{}"))
    result = agent_api.setup_vehicle("Car")
    assert sorted(result["wheels"].values()) == [f"Cylinder.{i}" for i in range(1, 5)]
    assert result["wheel_radius"] == pytest.approx(0.33, abs=0.005)
    assert scene.objects.get("Rim_1").parent.name == "Cylinder.1"


def test_hubcaps_on_a_one_piece_car_go_round_with_its_wheels(scene):
    car = scene.add(fakes.Object("Car", fakes.joined(
        [(fakes.body_mesh(), (0, 0, 0)), *((fakes.wheel_mesh(), p) for p in fakes.WHEELS.values())])))
    for corner, place in fakes.WHEELS.items():
        scene.add(fakes.Object(f"Hubcap_{corner}", fakes.wheel_mesh(0.18, 0.2), location=place, parent=car))
    result = agent_api.setup_vehicle("Car")
    assert result["method"] == "split" and result["wheel_radius"] == pytest.approx(0.33, abs=0.005), result
    assert all(scene.objects.get(f"Hubcap_{c}").parent.name == result["wheels"][c] for c in fakes.WHEELS)


def test_hubcaps_on_a_body_that_cannot_be_cut(scene):
    """On those alone it would stand with its tyres in the ground."""
    car = scene.add(fakes.Object("Car", fakes.joined(
        [(fakes.body_mesh(), (0, 0, 0)), *((fakes.wheel_mesh(), p) for p in fakes.WHEELS.values())])))
    car.modifiers.append(SimpleNamespace(type="MIRROR", name="Mirror", show_viewport=True, show_render=True))
    for corner, place in fakes.WHEELS.items():
        scene.add(fakes.Object(f"Hubcap_{corner}", fakes.wheel_mesh(0.18, 0.2), location=place, parent=car))
    result = agent_api.setup_vehicle("Car")
    assert result["method"] == "virtual" and len(result["component"]["wheel_data"]) == 4
    assert "The wheels in 'Car' could not be separated" in result["warnings"][0]
    assert not any("drawn inside the ground" in line for line in result["warnings"])


def test_rims_with_nothing_round_them_are_the_wheels(scene):
    fakes.add_car(scene, names="Rim_{}")
    result = agent_api.setup_vehicle("Car")
    assert result["wheels"] == {c: f"Rim_{c.upper()}" for c in fakes.WHEELS} and result["warnings"] == []


def test_what_is_called_a_wheel_and_is_none(scene):
    """The engine goes by names alone, so these must not be left to it."""
    car = scene.add(fakes.Object("Car", fakes.box_mesh((-0.9, -2.1, 0.0), (0.9, 2.1, 1.4))))
    for name, y in (("Wheel_Axle_Front", -1.3), ("Wheel_Axle_Rear", 1.3)):
        scene.add(fakes.Object(name, fakes.wheel_mesh(0.05, 1.5), location=(0, y, 0.33), parent=car))
    column = scene.add(fakes.Object("SteeringWheel", parent=car, location=(0.3, -0.4, 0.9)))
    scene.add(fakes.Object("Rim", fakes.wheel_mesh(0.2, 0.05), parent=column))
    result = agent_api.setup_vehicle("Car")
    assert result["method"] == "virtual" and len(result["component"]["wheel_data"]) == 4


def test_a_body_below_its_wheels_is_only_drawn_there(scene):
    car = scene.add(fakes.Object("Car", fakes.box_mesh((-0.9, -2.1, -0.1), (0.9, 2.1, 1.4))))
    for corner, place in fakes.WHEELS.items():
        scene.add(fakes.Object(f"wheel_{corner}", fakes.wheel_mesh(), location=place, parent=car))
    warning, = agent_api.setup_vehicle("Car")["warnings"]
    assert "0.10 m lower than the wheels" in warning and "still drives" in warning and "scrape" not in warning


def test_a_scaled_and_tipped_import_is_made_upright_in_metres(scene):
    """A Y-up model at a tenth of its size, as importers leave it."""
    mesh = fakes.joined([(fakes.body_mesh(), (0, 0, 0)), *((fakes.wheel_mesh(), p) for p in fakes.WHEELS.values())])
    up = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0.0]])  # the inverse of the object's own turn
    mesh.points = mesh.points @ up.T * 10
    car = scene.add(fakes.Object("Car", mesh))
    basis = np.eye(4)
    basis[:3, :3] = up.T * 0.1
    car.matrix_basis = fakes.Matrix(basis)
    result = agent_api.setup_vehicle("Car")
    assert result["ok"], result
    check_wheels(scene, result)
    assert car.matrix_world.a == pytest.approx(np.eye(4), abs=1e-9)
    assert result["size"]["length"] == pytest.approx(4.2)


def test_naming_the_body_uses_the_root(scene):
    root = scene.add(fakes.Object("CarRoot"))
    scene.add(fakes.Object("Body", fakes.body_mesh(), parent=root))
    for corner, place in fakes.WHEELS.items():
        scene.add(fakes.Object(f"wheel_{corner}", fakes.wheel_mesh(), location=place, parent=root))
    result = agent_api.setup_vehicle("Body")
    assert result["object"] == "CarRoot" and "'CarRoot'" in result["warnings"][0]
    check_wheels(scene, result)


def test_a_wheel_on_the_dashboard_does_not_make_the_body_the_car(scene):
    root = scene.add(fakes.Object("CarRoot"))
    body = scene.add(fakes.Object("Body", fakes.body_mesh(), parent=root))
    scene.add(fakes.Object("Dash_Wheel", fakes.wheel_mesh(0.18, 0.04), location=(0.4, -0.6, 1.0), parent=body))
    for corner, place in fakes.WHEELS.items():
        scene.add(fakes.Object(f"wheel_{corner}", fakes.wheel_mesh(), location=place, parent=root))
    assert agent_api.setup_vehicle("Body")["object"] == "CarRoot"


def add_steering(scene, parent, name, place):
    return scene.add(fakes.Object(name, parent=scene.objects.get(parent), location=place))


def test_front_wheels_on_steering_pivots(scene):
    """The wheels are named, not the pivots: a caliper on one must not go round."""
    car = scene.add(fakes.Object("Car", fakes.body_mesh()))
    for corner, place in fakes.WHEELS.items():
        front = corner[0] == "f"
        on = add_steering(scene, "Car", f"Steering_{corner.upper()}", place) if front else car
        wheel = fakes.Object(f"Wheel_{corner.upper()}", fakes.wheel_mesh(), location=(0, 0, 0) if front else place, parent=on)
        scene.add(wheel)
        if front:
            scene.add(fakes.Object(f"Caliper_{corner}", fakes.box_mesh((-0.05, 0.1, 0), (0.05, 0.2, 0.15)), parent=on))
    result = agent_api.setup_vehicle("Car")
    assert result["wheels"] == {c: f"Wheel_{c.upper()}" for c in fakes.WHEELS} and result["warnings"] == []
    assert scene.objects.get("Caliper_fl").parent.name == "Steering_FL"


def test_a_lorry_on_steering_pivots_is_left_to_the_engine(scene):
    lorry = scene.add(fakes.Object("Lorry", fakes.body_mesh()))
    for number, place in enumerate(LORRY, 1):
        on = add_steering(scene, "Lorry", f"Steer_{number}", place) if number < 3 else lorry
        scene.add(fakes.Object(f"Wheel_{number}", fakes.wheel_mesh(), location=(0, 0, 0) if number < 3 else place, parent=on))
    result = agent_api.setup_vehicle("Lorry")
    assert (result["wheels"], result["wheel_count"], result["warnings"]) == (None, 6, [])


def test_a_bike_with_its_wheel_in_the_steering_is_left_to_the_engine(scene):
    add_bike(scene, {"Wheel_Rear": BIKE[1]})
    scene.add(fakes.Object("Wheel_Front", fakes.wheel_mesh(0.33, 0.1), parent=add_steering(scene, "Bike", "Steering", BIKE[0])))
    result = agent_api.setup_vehicle("Bike")
    assert (result["method"], result["wheel_count"], result["component"].get("size"), result["warnings"]) == ("children", 2, None, [])


def test_a_lorry_on_bare_rims_in_the_steering_is_told_what_to_rename(scene):
    """The engine takes those for the steering wheel's."""
    lorry = scene.add(fakes.Object("Lorry", fakes.body_mesh()))
    for number, place in enumerate(LORRY, 1):
        on = add_steering(scene, "Lorry", f"Steer_{number}", place) if number < 3 else lorry
        name = f"Rim_{number}" if number < 3 else f"Wheel_{number}"
        scene.add(fakes.Object(name, fakes.wheel_mesh(), location=(0, 0, 0) if number < 3 else place, parent=on))
        if number == 1:  # with a strut on it the pivot has not the shape of a wheel, and its rim is what is found
            scene.add(fakes.Object("Strut", fakes.box_mesh((-0.05, -0.05, 0), (0.05, 0.05, 0.8)), parent=on))
    result = agent_api.setup_vehicle("Lorry")
    assert len(result["wheels"]) == 4 and any("rename Steer_1, Steer_2 to something without 'steer'" in line for line in result["warnings"])
    for number in (1, 2):
        scene.objects.get(f"Steer_{number}").name = f"Pivot_{number}"
    fixed = agent_api.setup_vehicle("Lorry")
    assert (fixed["wheels"], fixed["wheel_count"], fixed["warnings"]) == (None, 6, [])


@pytest.mark.parametrize("where", ["under the car", "beside it", "in a group"])
@pytest.mark.parametrize("places", [list(fakes.WHEELS.values()), LORRY, BIKE], ids=["car", "lorry", "bike"])
def test_covers_in_front_of_the_wheels_are_not_wheels(scene, places, where):
    """They stick out too far to be inside a tyre. Each goes round with its own."""
    truck = scene.add(fakes.Object("Truck", fakes.box_mesh((-0.2, -0.8, 0.35), (0.2, 0.8, 1.1)) if places is BIKE else fakes.body_mesh()))
    on = {"under the car": truck, "beside it": None, "in a group": scene.add(fakes.Object("Wheels", parent=truck))}[where]
    for number, (x, y, z) in enumerate(places, 1):
        out = 0.17 if x >= 0 else -0.17
        scene.add(fakes.Object(f"Wheel_{number}", fakes.wheel_mesh(), location=(x, y, z), parent=on))
        scene.add(fakes.Object(f"Wheel_Cover_{number}", fakes.wheel_mesh(0.3, 0.04), location=(x + out, y, z), parent=on))
    for result in (agent_api.setup_vehicle("Truck"), agent_api.setup_vehicle("Truck")):
        assert (result["wheel_count"], result["wheel_radius"], result["warnings"]) == (len(places), pytest.approx(0.33, abs=0.005), [])
        assert sorted((result["wheels"] or {}).values()) == (NUMBERED[:4] if len(places) == 4 else [])
    for number in range(1, len(places) + 1):
        assert scene.objects.get(f"Wheel_Cover_{number}").parent.name == f"Wheel_{number}"


def test_covers_with_no_wheel_behind_them_stay_on_the_car(scene):
    """A mudguard, and a disc where a wheel would be. Tyres with other names are still found, by shape."""
    car = scene.add(fakes.Object("Car", fakes.body_mesh()))
    group = scene.add(fakes.Object("Wheels", parent=car))
    for number, place in enumerate(fakes.WHEELS.values(), 1):
        scene.add(fakes.Object(f"Cylinder.{number}", fakes.wheel_mesh(), location=place, parent=group))
    for name, place in (("Wheel_Cover_Top", (0.8, -1.3, 0.55)), ("Wheel_Cover_5", (0.8, 0, 0.33))):
        scene.add(fakes.Object(name, fakes.wheel_mesh(0.3, 0.2), location=place, parent=group))
    result = agent_api.setup_vehicle("Car")
    assert (sorted(result["wheels"].values()), result["warnings"]) == ([f"Cylinder.{i}" for i in range(1, 5)], [])
    assert {scene.objects.get(name).parent.name for name in ("Wheel_Cover_Top", "Wheel_Cover_5")} == {"Wheels"}


def test_a_steering_wheel_does_not_hide_the_wheels_beside_the_bike(scene):
    add_bike(scene, {})
    add_steering(scene, "Bike", "Steering", (0, -0.4, 1.0))
    scene.add(fakes.Object("Rim", fakes.wheel_mesh(0.15, 0.03), parent=scene.objects.get("Steering")))
    for name, place in zip(("Wheel_Front", "Wheel_Rear"), BIKE):
        scene.add(fakes.Object(name, fakes.wheel_mesh(0.33, 0.1), location=place))
    result = agent_api.setup_vehicle("Bike")
    assert (result["method"], result["wheel_count"], result["warnings"]) == ("attached", 2, [])


def test_what_is_under_the_steering_is_not_counted(scene):
    """The engine turns two wheels here, so two is what the agent must read."""
    add_bike(scene, {"Wheel_Front": BIKE[0], "Wheel_Rear": BIKE[1]})
    fork = scene.add(fakes.Object("Steering", parent=scene.objects.get("Bike"), location=(0, -0.4, 0.33)))
    scene.add(fakes.Object("Hub", fakes.wheel_mesh(0.3, 0.05), parent=fork))
    assert agent_api.setup_vehicle("Bike")["wheel_count"] == 2


def test_rims_turn_with_their_wheels_and_strays_are_reported(scene):
    car = fakes.add_car(scene)
    scene.add(fakes.Object("Rim.FL", fakes.wheel_mesh(0.2, 0.1), location=fakes.WHEELS["fl"], parent=car))
    scene.add(fakes.Object("Seat", fakes.box_mesh((-0.2, -0.2, 0.5), (0.2, 0.2, 0.9))))
    result = agent_api.setup_vehicle("Car")
    assert scene.objects.get("Rim.FL").parent.name == "Wheel.FL"
    assert any("Seat" in line and "stay behind" in line for line in result["warnings"])


def test_a_static_body_from_setup_world_is_cleared(scene):
    car = fakes.add_car(scene)
    assert agent_api.setup_world()["static"] == 2  # the ground and the car
    agent_api.set_entities([{"object": "Wheel.FL", "components": {"body": {}}}])
    agent_api.setup_vehicle("Car")
    assert set(read_entity(car)["components"]) == {"vehicle"}
    assert read_entity(scene.objects.get("Wheel.FL"))["components"] == {}


def test_a_second_player_replaces_the_first(scene):
    fakes.add_car(scene, "Red")
    fakes.add_car(scene, "Blue", names="Blue_wheel_{}", location=(8, 0, 0))
    agent_api.setup_vehicle("Red")
    result = agent_api.setup_vehicle("Blue")
    assert any("'Red' was the player" in line for line in result["warnings"])
    red = read_entity(scene.objects.get("Red"))
    assert red["tags"] == [] and red["components"]["vehicle"]["controls"] == "none"
    assert agent_api.setup_vehicle("Red", player=False)["component"]["controls"] == "none"
    assert read_document(scene)["player"] == "Blue"


def test_advice_on_size_front_and_names(scene):
    car = fakes.add_car(scene)
    car.matrix_basis = fakes.Matrix(np.diag([0.1, 0.1, 0.1, 1.0]))
    result = agent_api.setup_vehicle("Car", front="+Y")
    text = " ".join(result["warnings"])
    assert "0.42 m long" in text and "front='-Y'" in text
    assert "is probably +Y or -Y" in " ".join(wheel_geometry.sanity_warnings(1.8, 4.2, 1.2, None, 0, "+X"))


@pytest.mark.parametrize("args, words", [
    ({"object": "Cra"}, "Close names: Car"), ({"object": "Car", "front": "+Z"}, "'front' is '+Z'"),
    ({"object": "Car", "preset": "tank"}, "sport, rally"), ({"object": "Car", "wheels": ["Wheel.FL"]}, "four different"),
    ({"object": "Car", "wheels": ["Car", "Wheel.FL", "Wheel.FR", "Wheel.RL"]}, "own wheels"),
])
def test_refusals_say_what_to_do(scene, args, words):
    fakes.add_car(scene)
    result = agent_api.setup_vehicle(args)  # the backend hands its whole params dict over
    assert result["ok"] is False and words in result["error"]
