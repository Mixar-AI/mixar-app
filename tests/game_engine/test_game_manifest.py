# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The scene's game data as a ``mixar.game/1`` manifest."""

import json
import math

import numpy as np
import pytest

from mixar.modules.game_engine.core import coords
from mixar.modules.game_engine.core.document import with_defaults
from mixar.modules.game_engine.core.manifest import build_manifest, game_title, number_checkpoints, resolve_wheels
from mixar.modules.game_engine.core.players import pick_player, shown_player


def placed(location=(0, 0, 0), euler=(0, 0, 0), scale=(1, 1, 1)):
    w, x, y, z = coords.quaternion_from_euler(euler)
    m = np.eye(4)
    m[:3, :3] = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                          [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                          [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]) * np.array(scale)
    m[:3, 3] = location
    return m.tolist()


def record(name, components=None, kind="MESH", parent=None, matrix=None, tags=(), **more):
    data = {"components": components or {}, "tags": list(tags)}
    if more.pop("active", None) is False:
        data["active"] = False
    return {"name": name, "kind": kind, "parent": parent, "matrix": matrix or placed(), "visible": True,
            "display_size": 0.5, "data": data, "descendants": (), **more}


def build(records, nodes=None, document=None, **more):
    nodes = {r["name"] for r in records if r["kind"] == "MESH"} if nodes is None else nodes
    return build_manifest(with_defaults(document or {}), records, nodes, **more)


def by_id(manifest):
    return {entity["id"]: entity for entity in manifest["entities"]}


def test_a_driving_game():
    manifest, errors, warnings = build(
        [record("Ground", {"body": {"type": "static", "collider": "mesh"}}),
         record("Car", {"vehicle": {"preset": "rally"}}, tags=["player"])],
        document={"title": "Canyon Run", "rules": {"mode": "free"}, "publish": {"url": "https://x"}}, engine="9.9.9")
    assert (errors, warnings) == ([], [])
    assert manifest["format"] == "mixar.game/1" and manifest["engine"] == "9.9.9"
    assert manifest["scene"] == "scene.glb" and manifest["player"] == "Car" and "publish" not in manifest
    assert by_id(manifest)["Car"] == {"id": "Car", "node": "Car", "tags": ["player"],
                                      "components": {"vehicle": {"preset": "rally"}}}
    json.dumps(manifest, allow_nan=False)


def test_a_volume_marker_becomes_a_sensor_in_gltf_space():
    volume = {"goal": {}, "body": {"type": "static", "sensor": True, "collider": "box"}}
    manifest, errors, _ = build([record("Finish", volume, "EMPTY", matrix=placed((3, -80, 2), (0, 0, 90), (12, 2, 5)))])
    entity = by_id(manifest)["Finish"]
    half = round(math.sqrt(0.5), 5)
    assert errors == [] and "node" not in entity and "scale" not in entity["transform"]
    assert entity["transform"]["position"] == [3, 2, 80]
    assert entity["transform"]["rotation"] == pytest.approx([0, half, 0, half], abs=1e-4)
    assert entity["components"]["body"]["size"] == pytest.approx([12, 5, 2])


def test_an_empty_coin_can_be_seen_and_a_mesh_coin_is_left_alone():
    manifest, _, _ = build([record("Coin", {"collectible": {}}, "EMPTY", matrix=placed(scale=(0.6, 0.6, 0.6))),
                            record("Gem", {"collectible": {}})])
    coin, gem = by_id(manifest)["Coin"], by_id(manifest)["Gem"]
    assert coin["primitive"]["shape"] == "sphere" and coin["primitive"]["radius"] == pytest.approx(0.3)
    assert "primitive" not in gem and gem["node"] == "Gem"


def test_an_empty_that_is_in_the_file_is_node_backed():
    """An Empty above a mesh is a node: the car's root usually is one."""
    manifest, errors, _ = build([record("CarRoot", {"vehicle": {}}, "EMPTY")], nodes={"CarRoot", "Body"})
    assert errors == [] and by_id(manifest)["CarRoot"]["node"] == "CarRoot"


def test_parents_come_first_and_a_marker_rides_on_a_moving_one():
    records = [
        record("A_Coin", {"collectible": {}}, "EMPTY", "Lift", placed((1, 0, 3))),
        record("Flag", {"goal": {}}, "EMPTY", "Rock", placed((0, 4, 0))),
        record("Lift", {"mover": {"to": [0, 5, 0]}}, matrix=placed((1, 0, 1), (0, 0, 90), (2, 2, 2))),
        record("Rock", {"body": {"type": "static"}}),
    ]
    manifest, _, _ = build(records)
    ids = [entity["id"] for entity in manifest["entities"]]
    assert ids.index("Lift") < ids.index("A_Coin")
    coin = by_id(manifest)["A_Coin"]
    # Up 2 m in the world is 1 in the frame of a parent scaled by 2, which the marker's own scale undoes.
    assert coin["parent"] == "Lift" and coin["transform"]["position"] == pytest.approx([0, 1, 0], abs=1e-4)
    assert coin["transform"]["scale"] == pytest.approx([0.5, 0.5, 0.5])
    assert coin["transform"]["rotation"] == pytest.approx([0, -math.sqrt(0.5), 0, math.sqrt(0.5)], abs=1e-4)
    flag = by_id(manifest)["Flag"]  # also under one that stands still: it may be switched off or destroyed
    assert flag["parent"] == "Rock" and flag["transform"]["position"] == pytest.approx([0, 0, -4])


def test_the_parent_is_the_nearest_one_in_the_game():
    chain = {"Tip": "Flag", "Flag": "Bone", "Bone": "Hand", "Hand": "Giant", "Giant": None, "Pin": "Cloak", "Cloak": "Giant"}
    records = [record("Giant", {"spinner": {}}, matrix=placed((5, 0, 0), (0, 0, 90))),
               record("Flag", {"trigger": {}}, "EMPTY", "Bone", placed((5, 3, 2))),
               record("Tip", {"trigger": {}}, "EMPTY", "Flag", placed((5, 3, 4))),
               record("Cloak", {"body": {}}, parent="Giant", visible=False),
               record("Pin", {"trigger": {}}, "EMPTY", "Cloak", placed((5, 0, 1)))]
    entities = by_id(build(records, nodes={"Giant", "Hand", "Bone"}, parents=chain)[0])
    assert [entities[name]["parent"] for name in ("Flag", "Tip", "Pin")] == ["Giant", "Flag", "Giant"]
    # 3 m along the world's Y is ahead of a giant turned to face it.
    assert entities["Flag"]["transform"]["position"] == pytest.approx([3, 2, 0], abs=1e-4)
    assert entities["Tip"]["transform"]["position"] == pytest.approx([0, 2, 0], abs=1e-4)
    assert "parent" not in entities["Giant"]


def test_parents_are_written_before_what_hangs_from_them():
    """The engine drops an entity whose parent is not there yet. Names and
    order are against it here: the deepest comes first in both."""
    chain = {"A_Tip": "B_Flag", "B_Flag": "C_Mast", "C_Mast": "D_Ship", "D_Ship": None}
    records = [record("A_Tip", {"trigger": {}}, "EMPTY", "B_Flag", placed((0, 0, 6))),
               record("B_Flag", {"goal": {}}, "EMPTY", "C_Mast", placed((0, 0, 4))),
               record("C_Mast", {"script": {}}, "EMPTY", "D_Ship", placed((0, 0, 2))),
               record("D_Ship", {"mover": {"to": [0, 5, 0]}})]
    for order in (records, records[::-1], records[2:] + records[:2]):
        manifest, errors, _ = build(order, parents=chain)
        assert errors == [] and [entity["id"] for entity in manifest["entities"]] == ["D_Ship", "C_Mast", "B_Flag", "A_Tip"]
        assert [entity.get("parent") for entity in manifest["entities"]] == [None, "D_Ship", "C_Mast", "B_Flag"]


@pytest.mark.parametrize("flat", [0, 1, 2])
def test_a_volume_scaled_to_nothing_on_one_axis_keeps_its_turn(flat):
    """The engine gives it a thickness, but it cannot know how it was turned."""
    scale = np.array([4.0, 5.0, 3.0])
    thin, full = (record("Pad", {"trigger": {}}, "EMPTY", matrix=placed((1, 2, 0), (20, 0, 30), size))
                  for size in (np.where(np.arange(3) == flat, 0, scale), scale))
    got, want = (np.array(by_id(build([r])[0])["Pad"]["transform"]["rotation"]) for r in (thin, full))
    assert got * np.sign(got @ want) == pytest.approx(want, abs=1e-4)  # q and -q are the same turn
    # And a parent like that is no reason for the build to stop.
    under = record("Tip", {"trigger": {}}, "EMPTY", "Raft", placed((1, 2, 3)))
    manifest, errors, _ = build([record("Raft", {"spinner": {}}, matrix=thin["matrix"]), under])
    assert errors == [] and np.isfinite(by_id(manifest)["Tip"]["transform"]["position"]).all()


@pytest.mark.parametrize("display, collider, extent", [
    ("CUBE", "box", {"size": [4, 4, 4]}), ("PLAIN_AXES", "box", {"size": [4, 4, 4]}), ("SPHERE", "sphere", {"radius": 2}),
])
@pytest.mark.parametrize("kind", ["trigger", "checkpoint", "goal", "hazard"])
def test_a_volume_on_a_plain_empty_is_as_large_as_it_is_drawn(kind, display, collider, extent):
    empty = record("Zone", {kind: {}}, "EMPTY", display_type=display, display_size=2.0)
    assert by_id(build([empty])[0])["Zone"]["components"]["body"] == {
        "type": "static", "sensor": True, "collider": collider, **extent}


def test_a_volume_keeps_what_was_said_about_it():
    def body(props, **more):
        found = record("Zone", {"trigger": {}, "body": props}, "EMPTY", display_size=2.0, **more)
        return by_id(build([found])[0])["Zone"]["components"]["body"]
    assert body({"sensor": True, "size": [1, 2, 3]}) == {"sensor": True, "size": [1, 2, 3]}
    assert body({"sensor": True, "collider": "none"}) == {"sensor": True, "collider": "none"}
    # A flattened ball is no ball.
    assert body({"sensor": True}, display_type="SPHERE", matrix=placed(scale=(2, 1, 1))) == {
        "sensor": True, "collider": "box", "size": [8, 4, 4]}


def test_what_is_missing_from_the_file():
    records = [record("Gone", {"body": {}}), record("Hidden", {"body": {}}, visible=False),
               record("Rope", {"body": {}}, "CURVE"), record("Set", {"body": {}}, "INSTANCE")]
    manifest, errors, warnings = build(records, nodes=set())
    assert manifest["entities"] == []
    assert "Gone" in errors[0] and "convert it to a mesh" in errors[1] and "make the instance real" in errors[2]
    assert len(warnings) == 1 and "Hidden is hidden" in warnings[0]


def test_wheel_names_survive_a_rename_and_a_duplicate():
    names = {c: f"wheel_{c}" for c in ("fl", "fr", "rl", "rr")}
    assert resolve_wheels({"wheels": names}, list(names.values())) == ({"wheels": names}, "")
    copied = [f"wheel_{c}.001" for c in names]
    assert resolve_wheels({"wheels": names}, copied)[0]["wheels"]["rl"] == "wheel_rl.001"
    assert "wheel_fl" in resolve_wheels({"wheels": names}, ["Body"])[1]
    _, errors, _ = build([record("Car", {"vehicle": {"wheels": names}}, descendants=["Body"])])
    assert "setup_vehicle" in errors[0]


def test_scripts():
    scripts = {"door": "export default class extends Behaviour {}", "intro": "export default (game) => {};"}
    manifest, _, _ = build([record("Gate", {"script": {"files": ["door", {"src": "script_door.js", "props": {"a": 1}}]}})],
                           document={"scripts": scripts})
    assert manifest["scripts"] == ["script_intro.js"]
    assert by_id(manifest)["Gate"]["components"]["script"]["files"] == [
        {"src": "script_door.js"}, {"src": "script_door.js", "props": {"a": 1}}]


def test_the_player():
    car, foot = {"components": {"vehicle": {}}, "tags": []}, {"components": {"character": {}}, "tags": ["player"]}
    parked = {"components": {"vehicle": {"controls": "none"}}, "tags": []}
    assert pick_player({"player": "Car"}, {"Car": car, "Man": foot}) == "Car"
    assert pick_player({"player": "Renamed"}, {"Car": car, "Man": foot}) == "Man"
    assert pick_player({}, {"Car": car, "Van": parked}) == "Car"
    assert pick_player({}, {"Car": car, "Bus": car}) is None and pick_player({}, {}) is None


def test_checkpoints_without_a_number_get_the_free_ones():
    entities = {name: {"components": {"checkpoint": props}, "tags": []}
                for name, props in {"C": {}, "A": {}, "Start": {"index": 0}, "Far": {"index": 2}}.items()}
    assert number_checkpoints(entities) == {"A": 1, "C": 3}


def test_titles():
    assert game_title({"title": "  Canyon \n Run "}, "Scene") == "Canyon Run"
    assert game_title({}, "Desert") == "Desert" and game_title({}, "Scene.001") == "Untitled Game"
    assert len(game_title({"title": "x" * 500}, "")) == 100


def test_an_inactive_entity_and_no_scene():
    manifest, _, _ = build([record("Crate", {"body": {}}, active=False)], has_scene=False)
    assert manifest["scene"] is None and by_id(manifest)["Crate"]["active"] is False


def test_a_game_with_no_player_body():
    """``"player": false``: nobody is the player, and the engine finds none by a tag either."""
    records = [record("Duck", {"mover": {"to": [4, 0, 0]}}, tags=["target"]),
               record("Old", {"character": {}}, tags=["player", "guest"]), record("Car", {"vehicle": {}}, tags=["player"])]
    data = {r["name"]: r["data"] for r in records}
    for player in (False, None, "Car"):
        manifest, errors, _ = build(records, document={"player": player})
        entities = by_id(manifest)
        assert errors == [] and manifest["player"] == {False: None, None: "Old", "Car": "Car"}[player]
        assert entities["Duck"]["tags"] == ["target"]
        assert entities["Old"]["tags"] == (["guest"] if player is False else ["player", "guest"])
        assert ("tags" in entities["Car"]) is (player is not False)
        assert shown_player(with_defaults({"player": player}), data) == (manifest["player"] or False)
    assert data["Old"]["tags"] == ["player", "guest"], "the scene keeps its tags"
    assert shown_player(with_defaults({}), {}) is None
