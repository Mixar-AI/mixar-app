# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The scene's game data: coordinates, the document, entities, the prop
mirror and what every agent function shares."""

import json
import math

import numpy as np
import pytest

from mixar.modules.game_engine.core import coords, document, entities, params, schema
from mixar.modules.game_engine.core.players import has_no_player

# -- coordinates --------------------------------------------------------------------


def test_positions_and_sizes():
    assert coords.position((1, 2, 3)) == [1, 3, -2]
    assert coords.size((1, 2, 3)) == [1, 3, 2]
    assert coords.position((0, 0, 0)) == [0, 0, 0] and "-0" not in str(coords.position((0, 0, 0)))


@pytest.mark.parametrize("blender, gltf", [("-Y", "+z"), ("+Y", "-z"), ("+X", "+x"), ("-X", "-x"), ("+Z", "+y")])
def test_axes(blender, gltf):
    assert coords.gltf_axis(blender) == gltf


def test_axis_names_are_forgiving():
    assert [coords.normalise_axis(a) for a in ("y", " -x", "+Z", "up", None)] == ["+Y", "-X", "+Z", None, None]


def _rotate(wxyz, v):
    w, q = wxyz[0], np.array(wxyz[1:])
    return np.asarray(v) + 2 * np.cross(q, np.cross(q, v) + w * np.asarray(v))


@pytest.mark.parametrize("euler", [(0, 0, 90), (30, 0, 0), (10, -45, 120), (180, 0, 0), (0, 90, 181)])
def test_a_rotation_means_the_same_in_both_spaces(euler):
    """Turning then converting is converting then turning."""
    turn = coords.quaternion_from_euler(euler)
    x, y, z, w = coords.rotation(turn)
    for v in ((1, 0, 0), (0, 1, 0), (0.3, -0.2, 0.9)):
        assert _rotate((w, x, y, z), coords.position(v)) == pytest.approx(coords.position(_rotate(turn, v)), abs=2e-4)
    assert w >= 0


def test_a_quarter_turn_about_z_is_about_y():
    half = math.sqrt(0.5)
    assert coords.rotation(coords.quaternion_from_euler((0, 0, 90))) == pytest.approx([0, half, 0, half], abs=1e-5)


def test_decompose_gives_back_what_made_the_matrix():
    turn = coords.quaternion_from_euler((20, 30, 40))
    basis = np.stack([_rotate(turn, axis) for axis in np.eye(3)], axis=1)
    m = np.eye(4)
    m[:3, :3], m[:3, 3] = basis * np.array([2, 3, 4]), (5, 6, 7)
    place, found, scale = coords.decompose(m)
    assert place == [5, 6, 7] and scale == pytest.approx([2, 3, 4])
    assert np.array(found) == pytest.approx(np.array(turn))
    m[:3, 0] *= -1  # mirrored: still a proper rotation
    _place, found, scale = coords.decompose(m)
    assert scale == pytest.approx([-2, 3, 4]) and np.array(found) == pytest.approx(np.array(turn))


# -- the document -------------------------------------------------------------------


def test_merge_patch():
    target = {"a": 1, "b": {"c": 2, "d": [1, 2]}}
    patched = document.merge_patch(target, {"a": None, "b": {"c": 3, "d": [9]}, "e": {"f": None, "g": 1}})
    assert patched == {"b": {"c": 3, "d": [9]}, "e": {"g": 1}}
    assert target == {"a": 1, "b": {"c": 2, "d": [1, 2]}}


def test_only_what_was_set_is_stored_and_null_brings_the_default_back():
    scene = {}
    full = document.patch_document(scene, {"title": "Canyon", "rules": {"mode": "race", "laps": 2}})
    assert json.loads(scene["mixar_game"]) == {"title": "Canyon", "rules": {"mode": "race", "laps": 2}}
    assert full["screens"] == {"title": True, "pause": True} and full["rules"]["laps"] == 2
    document.patch_document(scene, {"rules": {"mode": None}, "screens": {"title": False}})
    full = document.read_document(scene)
    assert full["rules"] == {"mode": "free", "laps": 2}
    assert full["screens"] == {"title": False, "pause": True}


@pytest.mark.parametrize("raw", [None, "", "{", "[]", 7, "null"])
def test_an_unreadable_document_is_an_empty_one(raw):
    assert document.read_document({"mixar_game": raw}) == document.DEFAULTS


def test_json_safe():
    value = document.json_safe({"a": np.float32(0.5), "b": np.array([1, 2]), "c": (1, float("nan")), 3: {4}})
    assert value == {"a": 0.5, "b": [1, 2], "c": [1, None], "3": [4]}
    json.dumps(value, allow_nan=False)


def test_patch_problems():
    assert document.patch_problems({"title": "x", "rules": None}) == []
    assert len(document.patch_problems({"title": 3, "rules": "race"})) == 2
    assert document.patch_problems([1])


def test_no_player_is_said_with_false_and_nothing_else():
    for player in (False, None, "Car"):
        assert document.patch_problems({"player": player}) == [], player
    for player in (True, 0, 1, [], {}):
        (problem,) = document.patch_problems({"player": player})
        assert "false for a game with no player" in problem, player
    scene = {}
    assert document.patch_document(scene, {"player": False})["player"] is False
    assert has_no_player(document.read_document(scene)) and json.loads(scene["mixar_game"]) == {"player": False}
    document.patch_document(scene, {"player": None})
    assert document.read_document(scene)["player"] is None and not has_no_player(document.read_document(scene))


# -- entities -----------------------------------------------------------------------


def test_props_merge_and_nulls_remove():
    before = {"components": {"body": {"type": "dynamic", "mass": 5}, "goal": {}}, "tags": ["crate"]}
    after = entities.merged(before, components={"body": {"mass": None, "friction": 1}, "goal": None}, tags=["red"])
    assert after == {"components": {"body": {"type": "dynamic", "friction": 1}}, "tags": ["crate", "red"]}
    assert entities.merged(before, components={"spinner": {}}, tags=[], replace=True) == {
        "components": {"spinner": {}}, "tags": []}
    assert entities.merged(before, active=False)["active"] is False
    assert "active" not in entities.merged({**before, "active": False}, active=True)


def test_storage_round_trip_and_clearing():
    obj = {}
    entities.write_entity(obj, {"components": {"body": {"mass": np.float32(2)}}, "tags": []})
    assert isinstance(obj["mixar_game"], str)
    assert entities.read_entity(obj) == {"components": {"body": {"mass": 2.0}}, "tags": []}
    entities.clear_entity(obj)
    assert obj == {}


@pytest.mark.parametrize("tags, components", [
    ({"mixar_role": "prop", "mixar_body": "rigid", "mixar_collision": "convex"},
     {"body": {"type": "dynamic", "collider": "hull"}}),
    ({"mixar_body": "static", "mixar_collision": "mesh"}, {"body": {"type": "static", "collider": "mesh"}}),
    ({"mixar_role": "pickup"}, {"collectible": {}}), ({"mixar_role": "spawn"}, {"spawn": {}}),
    ({"mixar_role": "player"}, {"character": {}}),
])
def test_engine_package_tags_stand_in(tags, components):
    assert entities.read_entity(dict(tags))["components"] == components


def test_clearing_an_object_with_engine_tags_sticks():
    obj = {"mixar_role": "pickup"}
    entities.clear_entity(obj)
    assert entities.read_entity(obj) == {"components": {}, "tags": []}


def test_the_nearest_tagged_ancestor_wins():
    parents = {"bolt": "wheel", "wheel": "car", "car": None}
    assert entities.nearest_entity("bolt", parents, {"car": 1}) == "car"
    assert entities.nearest_entity("bolt", parents, {"car": 1, "wheel": 1}) == "wheel"
    assert entities.nearest_entity("bolt", {"bolt": "a", "a": "bolt"}, {}) is None


# -- the prop mirror ----------------------------------------------------------------


def test_component_checks():
    errors, warnings = schema.check_components(
        {"bodyy": {}, "body": {"type": "fixed", "bounciness": 1, "mass": "5"}, "trigger": {"on_enter": [{"do": "winn"}]},
         "laser": {}}, "Crate", extra_types={"laser"})
    text = " | ".join(errors)
    assert "did you mean 'body'" in text and "static, dynamic, kinematic" in text and "did you mean 'win'" in text
    assert "laser" not in text and "body.mass should be a number" in text and len(errors) == 4
    assert len(warnings) == 1 and "unknown prop 'bounciness'" in warnings[0]


@pytest.mark.parametrize("components, words", [
    ({"mover": {}}, "mover needs \"to\" or \"path\""), ({"mover": {"to": [1, 2]}}, "mover.to should be [x, y, z]"),
    ({"mover": {"to": "Tower"}}, "mover.to should be [x, y, z]"), ({"mover": {"path": [1, 2, 3]}}, "a list of [x, y, z] points"),
    ({"mover": {"path": []}}, "mover needs"), ({"mover": {"to": [0, 1, 0], "speed": "fast"}}, "speed should be a number"),
    ({"mover": {"to": [0, 1, 0], "mode": "bounce"}}, "pingpong, loop, once"), ({"mover": True}, "must be an object of props"),
    ({"spinner": {"axis": "y"}}, "axis should be [x, y, z]"), ({"spinner": {"speed": True}}, "speed should be a number"),
    ({"body": {"size": [1, 2]}}, "size should be [x, y, z] or one number"), ({"body": {"sensor": "yes"}}, "true or false"),
    ({"hazard": {"damage": "lots"}}, "\"respawn\""), ({"trigger": {"on_enter": {"do": "win"}}}, "must be a list of actions"),
    ({"trigger": {"on_enter": [{"do": "teleport"}]}}, "teleport needs \"to\""),
    ({"trigger": {"on_enter": [{"do": "teleport", "to": [0, 1]}]}}, "to should be [x, y, z] or an entity id"),
    ({"character": {"animations": {"dance": "Dance"}}}, "idle, walk, run, jump and fall"),
    ({"vehicle": {"wheels": ["a", "b"]}}, "wheel object names"), ({"vehicle": {"wheel_data": [{"x": 1}]}}, "wheel_data should be"),
    ({"vehicle": {"size": [1, 2, 3]}}, "\"width\", \"height\" and \"length\""), ({"health": {"max": "full"}}, "max should be a number"),
    ({"checkpoint": {"index": "first"}}, "index should be a number"), ({"animation": {"clip": 3}}, "clip should be a string"),
    ({"sound": {}}, "sound needs \"name\""), ({"sound": {"src": "asset_engine.mp3"}}, "no sound files"),
    ({"sound": {"name": "kaboom"}}, "pickup, checkpoint, win"), ({"collectible": {"sound": "coin.wav"}}, "no sound files"),
    ({"trigger": {"on_enter": [{"do": "play_sound", "name": "ding"}]}}, "no sound files"),
])
def test_what_the_engine_could_not_use_is_an_error(components, words):
    errors, warnings = schema.check_components(components, "Lift")
    assert len(errors) == 1 and words in errors[0] and warnings == []


@pytest.mark.parametrize("components", [
    {"mover": {"to": [0, 5, 0]}}, {"mover": {"path": [[0, 0, 0], [1, 0, 0]], "speed": 2.5, "mode": "loop", "pause": 1}},
    {"hazard": {"filter": "player", "damage": "respawn"}}, {"checkpoint": {"index": 0, "filter": "rival"}},
    {"trigger": {"on_enter": [{"do": "play_sound", "name": "win", "volume": 0.5, "rate": 2}]}}, {"sound": {"name": "hit"}},
    {"vehicle": {"wheels": None, "wheel_data": None, "size": None}}, {"collectible": {"sound": ""}},
])
def test_what_the_engine_can_use_is_silent(components):
    assert schema.check_components(components, "Lift") == ([], [])


@pytest.mark.parametrize("hud, words", [
    ({"speed": "knots"}, "one of kmh, mph, ms"), ({"timer": "sideways"}, "\"up\" or \"down\""), ({"lap": "yes"}, "true or false"),
    ({"vars": ["fuel"]}, "an object of labels"), ({"controls": ["W"]}, "a list of"), ({"score": 3}, "a label"),
])
def test_the_hud(hud, words):
    errors, warnings = schema.check_hud(hud)
    assert len(errors) == 1 and words in errors[0] and warnings == []
    assert schema.check_hud({"speed": "ms", "left": True, "controls": [{"keys": ["W"], "does": "Drive"}]}) == ([], [])
    assert "did you mean 'speed'" in schema.check_hud({"sped": True})[1][0]


def test_the_camera():
    assert "use one of chase" in schema.check_camera({"mode": "drone"})[0][0]
    assert "camera.modes should be a list" in schema.check_camera({"modes": ["chase", "drone"]})[0][0]
    assert schema.check_camera({"mode": "follow", "modes": ["chase", "orbit"], "distance": 6}) == ([], [])


def test_actions_and_targets():
    assert schema.check_actions({"do": "win"}, "x")[0] and schema.check_actions(["win"], "x")[0]
    assert schema.check_actions([{"do": "boom"}], "x", extra_actions={"boom"}) == ([], [])
    assert schema.action_targets([{"do": "teleport", "target": "player", "to": [0, 0, 0]},
                                  {"do": "spawn", "source": "Coin", "at": "Pad"}]) == {("Coin", False), ("Pad", False)}
    assert schema.action_targets([{"do": "destroy", "target": "parent"}, {"do": "destroy", "target": "self"},
                                  {"do": "spawn", "source": "self"}, {"do": "set_camera", "target": "player"},
                                  {"do": "set_camera", "target": "other"}]) == {("parent", True), ("self", False), ("other", False)}


@pytest.mark.parametrize("binding, fits", [
    ("KeyH", True), ({"keys": ["KeyQ"], "scale": -1}, True), ([{"keys": "KeyE"}, "KeyF", {"gamepadAxis": 2}], True),
    ({"gamepadAxis": 1, "scale": -1, "half": True}, True), ({"gamepadAxis": 1, "half": 2}, False),
    ({"gamepadButton": [10, 4]}, True), (None, True), ([], True), (7, False), ("", False), ({"button": 3}, False),
    ({"scale": 1}, False), ({"keys": [7]}, False), ({"gamepadButton": 1.5}, False), ({"gamepadButton": "A"}, False), ([["KeyA"]], False),
])
def test_bindings(binding, fits):
    errors, warnings = schema.check_input({"actions": {"horn": binding}, "touch": False})
    assert (errors == []) == fits and warnings == [] and all("input.actions.horn" in line for line in errors)
    assert schema.check_input({"actions": ["KeyH"]})[0] and schema.check_input({}) == ([], [])


@pytest.mark.parametrize("touch, fits", [
    (False, True), (True, True), ({"layout": "stick"}, True), ({"buttons": ["jump", "interact"]}, True), ({}, True),
    ("stick", False), ({"layout": "wheel"}, False), ({"buttons": "jump"}, False), ({"buttons": [3]}, False), ({"layout": []}, False),
])
def test_touch_controls(touch, fits):
    errors, _warnings = schema.check_input({"touch": touch})
    assert (errors == []) == fits and all("input.touch" in line for line in errors)


@pytest.mark.parametrize("pointer, fits", [("look", True), ("aim", True), (None, True), ("mouse", False), ("", False), (True, False), (["aim"], False)])
def test_what_the_mouse_does(pointer, fits):
    errors, warnings = schema.check_input({"pointer": pointer, "actions": {"horn": "KeyH"}})
    assert (errors == []) == fits and warnings == [] and all("input.pointer" in line and "look, aim" in line for line in errors)


def test_rule_checks():
    errors, warnings = schema.check_rules({"mode": "racing", "lap": 3, "laps": "two", "on_win": [{"do": "nope"}]})
    text = " | ".join(errors)
    assert len(errors) == 3 and "rules.laps should be a number" in text and "did you mean 'laps'" in warnings[0]
    assert len(warnings) == 1 and schema.check_rules({"mode": "collect", "var": "gems"}) == ([], [])


# -- what the agent functions share ---------------------------------------------------


@params.agent_function
def paint(target, colour="red", *, size=None, **props):
    if target == "boom":
        raise RuntimeError("cannot open /Users/someone/secret/file.blend now")
    if target == "no":
        raise params.GameError("Pick another target.")
    return {"target": target, "colour": colour, "size": size, "props": props}


def test_a_whole_params_dict_is_spread_over_the_arguments():
    result = paint({"target": "a", "colour": None, "size": "[1, 2]", "gloss": 1, "session_id": "s", "props": {"wet": True}})
    assert result == {"ok": True, "target": "a", "colour": "red", "size": [1, 2], "props": {"gloss": 1, "wet": True}}


def test_failures_are_dicts_without_paths():
    failed = paint("boom")
    assert failed["ok"] is False and "RuntimeError" in failed["error"] and "/" not in failed["error"]
    assert paint("no") == {"ok": False, "error": "Pick another target."}
    assert paint({}) ["ok"] is False and paint("a", 1, 2, 3)["ok"] is False


def test_vectors():
    assert params.vector({"x": 1, "z": 2}, "at") == [1, 0, 2]
    for bad in ([1, 2], "abc", [1, 2, float("nan")], [1, 2, float("inf")], 5):
        with pytest.raises(params.GameError):
            params.vector(bad, "at")
