# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Every rule that stops a build or warns before one."""

import pytest
from test_game_manifest import placed, record

from mixar.modules.game_engine.core.colliders import Piece, choose_collider, fill_ratio, is_not_solid
from mixar.modules.game_engine.core.document import with_defaults
from mixar.modules.game_engine.core.validation import validate

WHEELS = {c: f"wheel_{c}" for c in ("fl", "fr", "rl", "rr")}
CAR = {"vehicle": {"wheels": WHEELS, "size": {"width": 1.8, "height": 1.2, "length": 4.2}}}
GROUND = {"player": "Car", "hit": "Ground", "solid": True, "drop": 0.0}


def check(*records, document=None, components=None, parents=None, visible=("Ground",), **more):
    records = list(records)
    if components is not None:
        records.append(record("Car", components, tags=["player"], descendants=list(WHEELS.values())))
    snapshot = {"document": with_defaults(document or {}), "records": records, "visible": list(visible),
                "parents": parents or {r["name"]: r["parent"] for r in records}, **more}
    result = validate(snapshot)
    return " | ".join(result["errors"]), " | ".join(result["warnings"])


def test_a_good_game_is_silent():
    assert check(record("Ground", {"body": {}}), components=CAR, meshes={}, images={}, ground=GROUND) == ("", "")


@pytest.mark.parametrize("components, words", [
    ({**CAR, "body": {}}, "body beside its vehicle"), ({"character": {}, "body": {}}, "body beside its character"),
    ({**CAR, "character": {}}, "both a vehicle and a character"), ({"vehicle": {}}, ""),
    ({**CAR, "laser": {}}, "unknown component 'laser'"), ({**CAR, "goal": {"on_reach": [{"do": "wn"}]}}, "did you mean 'win'"),
    ({**CAR, "script": {"files": [{"src": "script_nope.js"}]}}, "does not exist"), ({**CAR, "script": {}}, "needs \"files\""),
    ({**CAR, "trigger": {"on_enter": [{"do": "destroy", "target": "Bomb"}]}}, "names 'Bomb'"),
    ({**CAR, "trigger": {"on_enter": [{"do": "destroy", "target": "parent"}]}}, "no entity above the one with this list"),
    ({**CAR, "trigger": {"on_enter": [{"do": "spawn", "source": "self"}]}}, "where only an entity's name will do"),
    ({**CAR, "trigger": {"on_enter": [{"do": "set_camera", "mode": "orbit", "target": "parent"}]}}, "or the target of set_camera"),
    ({"vehicle": {"wheels": {**WHEELS, "fl": "gone"}}}, ""),
    ({"vehicle": {**CAR["vehicle"], "shell": "car"}}, ""), ({"vehicle": {**CAR["vehicle"], "shell": "box"}}, ""),
    ({"vehicle": {**CAR["vehicle"], "shell": None}}, ""),
    ({"vehicle": {**CAR["vehicle"], "shell": "truck"}}, "use one of car, box"),
    ({**CAR, "health": {"on_zero": [{"do": "respawn"}]}}, ""),
])
def test_component_errors(components, words):
    errors, _ = check(components=components)
    assert words in errors and bool(errors) == bool(words)


def test_wheels_that_are_not_there():
    bare = record("Car", CAR, tags=["player"])
    assert "wheels are not under it" in check(bare)[0]
    assert "no wheels set up" in check(record("Car", {"vehicle": {}}, tags=["player"]))[0]
    wheel = {"x": 0.8, "y": 0.3, "z": 1.3, "radius": 0.3, "front": True}
    assert check(record("Car", {"vehicle": {"wheel_data": [wheel] * 4}}, tags=["player"]))[0] == ""
    assert "wheel_data should be" in check(record("Car", {"vehicle": {"wheel_data": [{}] * 4}}, tags=["player"]))[0]
    # With neither, the engine turns every wheel it finds by name.
    for under, error in ((["Wheel_1", "Wheel_2", "Wheel_3"], ""), (["Wheel_1", "Seat"], "no wheels set up")):
        assert error in check(record("Car", {"vehicle": {}}, tags=["player"], descendants=under))[0]
        assert bool(error) == bool(check(record("Car", {"vehicle": {}}, tags=["player"], descendants=under))[0])


def test_the_player():
    assert "There is no player" in check()[0]
    errors, _ = check(components=CAR, document={"player": "Cat"})
    assert errors == "" and "'Cat' no longer exists" in check(components=CAR, document={"player": "Cat"})[1]
    assert "The player is 'Cat'" in check(document={"player": "Cat"})[0]
    assert "also listen" in check(record("Bus", {"vehicle": {"wheel_data": [1]}}), components=CAR)[1]


GALLERY = {"player": False, "camera": {"mode": "fixed", "node": "Camera"}, "input": {"pointer": "aim"},
           "rules": {"mode": "free", "time_limit": 30, "on_time_up": "win"}}
DUCK = record("Duck", {"body": {}, "mover": {"to": [4, 0, 0]}}, tags=["target"])


def test_a_missing_player_says_how_to_have_none():
    errors, _ = check(DUCK)
    assert "There is no player: run setup_vehicle or setup_character" in errors and "set \"player\": false" in errors
    assert "There is no player" in check(DUCK, document={"player": None})[0], "null is automatic, not an opt-out"


def test_a_game_with_no_player_is_a_game():
    assert check(DUCK, document=GALLERY) == ("", "")
    assert check(document={"player": False}) == ("", "")
    # Whatever is tagged or could be driven, nobody is the player.
    assert check(record("Hero", {"health": {}}, tags=["player"]), document=GALLERY) == ("", "")


@pytest.mark.parametrize("rules, error", [
    ({"mode": "race"}, "The mode is race, whose checkpoints only a player can pass"),
    ({"mode": "time_trial"}, "The mode is time_trial, whose checkpoints only a player can pass"),
    ({"mode": "reach_goal"}, "The mode is reach_goal, but the game has no player"),
    ({"mode": "collect"}, "set a target_score"), ({"mode": "collect", "target_score": 5}, ""),
    ({"mode": "survive"}, "needs a time_limit"), ({"mode": "survive", "time_limit": 20}, ""), ({"mode": "free"}, ""),
])
def test_modes_that_need_a_player(rules, error):
    errors, warnings = check(DUCK, document={"player": False, "rules": rules})
    assert error in errors and bool(errors) == bool(error) and " | " not in errors, "one line for one problem"
    assert warnings == ""


def test_a_goal_something_else_can_reach():
    document = {"player": False, "rules": {"mode": "reach_goal"}}
    marble = record("Marble", {"body": {"type": "dynamic"}}, tags=["marble"])
    assert "give one the \"filter\"" in check(marble, record("Hole", {"goal": {}}, "EMPTY"), document=document)[0]
    assert check(marble, record("Hole", {"goal": {"filter": "marble"}}, "EMPTY"), document=document) == ("", "")


@pytest.mark.parametrize("records, document, words", [
    ([record("Car", CAR, descendants=list(WHEELS.values()))], {}, "listen to the player's keys, but the game has no player "
                                                                  "(\"player\": false): Car. Set their controls"),
    ([record("Car", {"vehicle": {**CAR["vehicle"], "controls": "none"}}, descendants=list(WHEELS.values()))], {}, ""),
    ([], {"rules": {"lives": 3, "fall_y": -8}}, "do nothing, because the game has no player (\"player\": false): "
                                                "rules.lives, rules.fall_y."),
    ([record("Start", {"spawn": {}}, "EMPTY")], {}, "the spawn Start"),
    ([record("Start", {"spawn": {"for": "Duck"}}, "EMPTY")], {}, ""),
    ([record("Coin", {"collectible": {}}, "EMPTY")], {}, "wait for a player"),
    ([record("Zone", {"trigger": {}}, "EMPTY")], {}, "Zone (trigger)"),
    ([record("Zone", {"trigger": {"filter": "target"}}, "EMPTY")], {}, ""),
    ([], {"camera": {"mode": "chase"}}, "The camera is set to follow the player"),
    ([], {"camera": {"mode": "chase", "target": "Duck"}}, ""), ([], {"camera": {"mode": "orbit"}}, ""),
    ([], {"rules": {"on_win": [{"do": "respawn", "target": "player"}]}}, "whose target is \"player\", but the game has no "
                                                                         "player (\"player\": false): rules.on_win."),
])
def test_what_does_nothing_without_a_player(records, document, words):
    errors, warnings = check(DUCK, *records, document={"player": False, **document})
    assert errors == "" and words in warnings and bool(warnings) == bool(words) and " | " not in warnings


@pytest.mark.parametrize("rules, error, warning", [
    ({"time_limit": 30, "on_time_up": "win"}, "", ""), ({"time_limit": 30, "on_time_up": "lose"}, "", ""),
    ({"on_time_up": "win"}, "", "there is no time_limit"), ({"time_limit": 30, "on_time_up": "end"}, "use one of win, lose", ""),
    ({"mode": "survive", "time_limit": 30, "on_time_up": "win"}, "", ""),
    ({"mode": "survive", "time_limit": 30, "on_time_up": "lose"}, "is won when the time runs out", ""),
])
def test_what_the_end_of_the_time_is(rules, error, warning):
    errors, warnings = check(components=CAR, document={"rules": rules})
    assert error in errors and bool(errors) == bool(error)
    assert warning in warnings and bool(warnings) == bool(warning)


@pytest.mark.parametrize("rules, markers, error, warning", [
    ({"mode": "race"}, [], "index 0", ""), ({"mode": "race"}, [1, 2, 3], "index 0", "should count"),
    ({"mode": "race"}, [0, 1, 2], "", ""), ({"mode": "time_trial"}, [0], "", "fewer than 3"),
    ({"mode": "race"}, [0, 1, 1, 2], "", "same index"), ({"mode": "race"}, [None, None, None], "", ""),
    ({"mode": "reach_goal"}, [], "there is no goal", ""), ({"mode": "collect"}, [], "nothing to collect", ""),
    ({"mode": "race", "laps": 1}, [0, 1, 2], "", ""), ({"mode": "race", "laps": 0}, [0, 1, 2], "a race has 1 to 999", ""),
    ({"mode": "time_trial", "laps": 0, "time_limit": 60}, [0, 1, 2], "", ""),
    ({"mode": "time_trial", "laps": -1}, [0, 1, 2], "0 in a time_trial", ""),
    ({"mode": "survive"}, [], "needs a time_limit", ""), ({"mode": "racing"}, [], "use one of free", ""),
    ({"on_win": [{"do": "set_active", "target": "Door"}]}, [], "rules.on_win names 'Door'", ""),
])
def test_rules(rules, markers, error, warning):
    points = [record(f"CP{i}", {"checkpoint": {} if index is None else {"index": index}}, "EMPTY")
              for i, index in enumerate(markers)]
    errors, warnings = check(*points, components=CAR, document={"rules": rules})
    assert error in errors and bool(errors) == bool(error)
    assert warning in warnings and bool(warnings) == bool(warning)


def test_a_sprint_needs_no_finish_line_of_its_own():
    goal = record("Finish", {"goal": {}}, "EMPTY")
    assert check(goal, components=CAR, document={"rules": {"mode": "race"}}) == ("", "")


def test_a_target_score_nobody_can_reach():
    coin = record("Coin", {"collectible": {"value": 2}}, "EMPTY")
    rules = {"rules": {"mode": "collect", "target_score": 5}}
    assert "worth 2" in check(coin, components=CAR, document=rules)[1]
    coin["data"]["components"]["collectible"]["respawn"] = 3
    assert check(coin, components=CAR, document=rules)[1] == ""


def test_scale_after_the_setup():
    def scaled(scale, components=CAR):
        return record("Car", components, matrix=placed(scale=scale), tags=["player"], descendants=list(WHEELS.values()))
    assert "different on each axis" in check(scaled((1, 2, 1)))[0]
    # An even one is the engine's to measure; a car cut for another size is not.
    assert check(scaled((2, 2, 2)), sizes={"Car": [1.8, 4.2, 1.2]}) == ("", "")
    errors, warnings = check(scaled((2, 2, 2)), sizes={"Car": [3.6, 8.4, 2.4]})
    assert errors == "" and "is 8.40 m long but was 4.20 m when it was set up" in warnings
    stuck = scaled((1, 2, 1))
    stuck["blocker"] = "it has constraints: remove them (obj.constraints.clear())"
    assert "cannot apply it because it has constraints: remove them" in check(stuck)[0]
    # A stretched crate is fine: the engine reads its mesh in metres.
    assert check(record("Crate", {"body": {"type": "dynamic"}}, matrix=placed(scale=(1, 2, 1))), components=CAR) == ("", "")
    tiny = {"vehicle": {**CAR["vehicle"], "size": {"length": 0.4}}}
    assert "0.40 m long" in check(components=tiny)[1]


@pytest.mark.parametrize("scale", [(1, 1, 1.2), (0.01, 0.01, 0.01), (1, 2, 1.5)])
def test_a_character_may_have_any_scale(scale):
    """The engine moves it whole; only its height has to fit what is seen."""
    def hero(measured):
        return check(record("Hero", {"character": {"height": 1.8}}, matrix=placed(scale=scale), tags=["player"]),
                     sizes={"Hero": [0.6, 0.4, measured]})
    assert hero(1.8) == ("", "")
    errors, warnings = hero(3.6)
    assert errors == "" and "3.60 m tall but its \"height\" is 1.80 m: run setup_character" in warnings


def hidden(name, components, kind="MESH", **more):
    return record(name, components, kind, visible=False, hidden=True, **more)


def test_a_hidden_player():
    errors, _ = check(hidden("Car", CAR, tags=["player"], descendants=list(WHEELS.values())))
    assert "The player Car is hidden, so it is not in the game" in errors and "no player" not in errors
    # Even when another could take its place: that is not the game that was made.
    rival = record("Rival", {"vehicle": {"controls": "none"}}, descendants=["Wheel_1", "Wheel_2"])
    assert "The player Car is hidden" in check(rival, hidden("Car", CAR, tags=["player"], descendants=list(WHEELS.values())))[0]


def test_what_else_is_hidden_is_named():
    door = hidden("Door", {"body": {}})
    lever = record("Lever", {"trigger": {"on_enter": [{"do": "set_active", "target": "Door"}]}}, "EMPTY")
    errors, warnings = check(door, lever, components=CAR, document={
        "rules": {"on_win": [{"do": "destroy", "target": "Door"}]}, "camera": {"target": "Door"}})
    assert errors == ""
    for words in ("Lever.trigger.on_enter names Door, which is hidden", "rules.on_win names Door, which is hidden",
                  "camera.target is Door, which is hidden", "\"active\": false"):
        assert words in warnings
    knob = record("Knob", {"trigger": {}}, "EMPTY", "Door")
    assert "Knob is under Door, which is hidden" in check(door, knob, components=CAR)[1]


@pytest.mark.parametrize("document, where", [
    ({"settings": {"music": "theme.mp3"}}, "settings.music"), ({"theme": {"logo": "logo.png?v=2"}}, "theme.logo"),
    ({"hud": {"icon": "heart.svg"}}, "hud.icon"),
])
def test_files_no_game_can_ship(document, where):
    _, warnings = check(components=CAR, document=document)
    assert f"{where} names the file" in warnings and "pickup, checkpoint, win" in warnings


def test_input_that_the_engine_would_drop():
    """Stored by hand or by an older version, past ``configure_game``."""
    assert "input.actions.horn" in check(components=CAR, document={"input": {"actions": {"horn": 7}}})[0]
    assert "input.touch" in check(components=CAR, document={"input": {"touch": {"buttons": "jump"}}})[0]
    assert check(components=CAR, document={"input": {"actions": {"horn": "KeyH"}, "touch": False}})[0] == ""


def test_files_in_scripts_and_their_props():
    horn = "import { Behaviour } from 'mixar';\nexport default class A extends Behaviour { start() { %s } }"
    used = {**CAR, "script": {"files": [{"src": "script_horn.js", "props": {"clip": "horn.wav"}}]}}
    errors, warnings = check(components=used, document={"scripts": {"horn": horn % ""}})
    assert errors == "" and "Car.script.files.clip names the file 'horn.wav'" in warnings
    used["script"]["files"][0].pop("props")
    errors, _ = check(components=used, document={"scripts": {"horn": horn % "this.game.audio.play('horn.wav');"}})
    assert "Script 'horn'" in errors and "horn.wav" in errors
    assert check(components=used, document={"scripts": {"horn": horn % "this.game.audio.play('hit');"}}) == ("", "")


def test_a_solid_part_of_a_car():
    part = record("wheel_fl", {"body": {}}, parent="Car")
    assert "part of the vehicle Car" in check(part, components=CAR, parents={"wheel_fl": "Car", "Car": None})[0]
    part["data"]["components"]["body"]["sensor"] = True
    assert check(part, components=CAR, parents={"wheel_fl": "Car", "Car": None})[0] == ""


@pytest.mark.parametrize("ground, error, warning", [
    ({"hit": None, "solid": False, "drop": None}, "nothing under Car", ""), ({"solid": False}, "run setup_world", ""),
    ({"drop": 12.0}, "", "12.0 m above"), ({"drop": -1.0}, "", "1.00 m inside"), ({"drop": 0.5}, "", ""),
])
def test_what_the_player_stands_on(ground, error, warning):
    errors, warnings = check(components=CAR, meshes={}, images={}, ground={**GROUND, **ground})
    assert error in errors and bool(errors) == bool(error) and warning in warnings and bool(warnings) == bool(warning)


def test_budgets():
    heavy = {"Ground": {"triangles": 2_000_000, "lo": [0, 0, 0], "hi": [50_000, 1, 1]}}
    _, warnings = check(record("Ground", {"body": {"collider": "mesh"}}), components=CAR, meshes=heavy,
                        images={"Rock": [8192, 8192], "Sky": [8192, 8192]}, ground=GROUND)
    for words in ("2,000,000 triangles, slow", "exact collider of Ground", "Rock (8192x8192)", "heavy for a phone",
                  "50,000.0 m across"):
        assert words in warnings


def test_the_document():
    errors, warnings = check(components=CAR, document={"camera": {"target": "Ca"}, "theme": {"accent": "green"}})
    assert "use one of chase" in check(components=CAR, document={"camera": {"mode": "drone"}})[0]
    assert "camera.target is 'Ca'" in errors and "did you mean 'Car'" in errors and "theme.accent" in warnings


def test_what_the_export_leaves_out():
    _, warnings = check(components=CAR, visible=(), unexported=[["Sign", "FONT"], ["Trees", "INSTANCE"]])
    assert "no visible mesh" in warnings and "Sign (text object), Trees (collection instance)" in warnings


def test_scripts():
    behaviour = "import { Behaviour } from 'mixar';\nexport default class A extends Behaviour {}"
    errors, warnings = check(components=CAR, document={"scripts": {"Bad-Name": "export default 1", "x": "import 'three'", "a": behaviour}})
    assert "'Bad-Name' must match" in errors and "Script 'x'" in errors and "no entity uses it" in warnings
    mine = "import { registerComponent } from 'mixar';\nregisterComponent(class { static type = 'laser'; });\nexport default () => {};"
    assert check(components={**CAR, "laser": {}}, document={"scripts": {"laser": mine}}) == ("", "")


# -- colliders ----------------------------------------------------------------------


@pytest.mark.parametrize("name, size, fill, collider", [
    ("Ground", (50, 50, 0), None, "mesh"), ("Terrain", (50, 50, 8), None, "mesh"), ("Crate", (1, 1, 1), 1.0, "box"),
    ("Wall", (20, 0.3, 3), 1.0, "box"), ("Rock", (1.5, 1.2, 1), 0.55, "hull"), ("Boulder", (4, 4, 4), 0.6, "hull"),
    ("House", (12, 9, 7), 0.7, "mesh"), ("Barrel", (0.6, 0.6, 0.9), 0.78, "hull"), ("Arch", (6, 1, 5), 0.4, "mesh"),
    ("Ramp", (4, 6, 1.5), 0.5, "mesh"), ("Fence", (2, 0.1, 1), None, "hull"),
])
def test_colliders(name, size, fill, collider):
    assert choose_collider(Piece(name, size, 100, fill)) == collider


def test_scenery_nothing_should_bump_into():
    assert is_not_solid(Piece("Cloud.003", (9, 9, 3), 10, None)) and is_not_solid(Piece("grass_tuft", (0.2, 0.2, 0.3), 10, None))
    assert not is_not_solid(Piece("Grass", (60, 60, 0), 10, None)) and not is_not_solid(Piece("Skyscraper", (20, 20, 90), 10, 1))


def test_fill_ratio():
    import game_fakes as fakes

    def ratio(mesh):
        return fill_ratio(mesh.points + [100, 5, 3], mesh.loop_triangles.arrays["vertices"])

    assert ratio(fakes.box_mesh((0, 0, 0), (1, 2, 3))) == pytest.approx(1)
    assert ratio(fakes.wheel_mesh(1, 1, 64)) == pytest.approx(0.785, abs=0.01)
    open_box = fakes.box_mesh((0, 0, 0), (1, 1, 1))
    open_box.faces = open_box.faces[:-1]
    assert ratio(open_box) is None and fill_ratio([[0, 0, 0]], []) is None
