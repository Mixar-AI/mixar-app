# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A playtest's steps going in, and its facts coming out."""

import math

import pytest

from mixar.modules.game_engine.core.playtest_steps import StepError, normalise
from mixar.modules.game_engine.core.playtest_summary import summarise


def test_steps_are_made_regular():
    steps, warnings = normalise([{"set": {"throttle": 1, "handbrake": True, "steer": None}, "seconds": 3}, {"seconds": 1}])
    assert steps == [{"set": {"throttle": 1.0, "handbrake": 1.0, "steer": None}, "seconds": 3.0},
                     {"set": {}, "seconds": 1.0}]
    assert warnings == []
    assert normalise('[{"set": {"jump": 1}}]')[0] == [{"set": {"jump": 1.0}, "seconds": 1.0}]
    assert normalise({"set": {"jump": 1}})[0] == normalise([{"set": {"jump": 1}}])[0]
    assert normalise([])[0] == normalise(None)[0] == [{"set": {}, "seconds": 1.0}]


def test_unknown_actions_and_big_values_are_warnings():
    steps, warnings = normalise([{"set": {"throtle": 1, "honk": 1, "steer": -3}}, {"set": {"honk": 0}}], ["honk"])
    assert steps[0]["set"]["steer"] == -1.0
    assert warnings == ['The game has no action "throtle"; did you mean "throttle"?',
                        '"steer" goes from -1 to 1; -3 was cut to -1']


def test_a_step_may_aim():
    steps, warnings = normalise([{"aim": "Duck_1", "seconds": 2}, {"aim": [0.2, -1], "set": {"fire": 1}}, {"aim": None}, {}], (), {"Duck_1": {}})
    assert steps == [{"set": {}, "seconds": 2.0, "aim": "Duck_1"}, {"set": {"fire": 1.0}, "seconds": 1.0, "aim": [0.2, -1.0]},
                     {"set": {}, "seconds": 1.0, "aim": None}, {"set": {}, "seconds": 1.0}]
    assert warnings == []
    assert normalise([{"aim": [3, 0]}]) == ([{"set": {}, "seconds": 1.0, "aim": [1.0, 0.0]}],
                                            ["The view goes from -1 to 1 each way; the aim at [3, 0] was cut to [1, 0]"])
    # Only where the names are known: the shape is looked at before there is a build.
    assert normalise([{"aim": "Duk_1"}])[1] == []
    assert normalise([{"aim": "Duk_1"}, {"aim": "Duk_1"}], (), ["Duck_1", "Car"])[1] == [
        'Nothing in the game is called "Duk_1" to aim at, unless a script makes it; did you mean "Duck_1"?']


@pytest.mark.parametrize("bad", ["", " ", 3, True, {}, [], [1], [0, 1, 0], [0, "1"], [0, None], [0, math.nan], {"x": 0, "y": 0}])
def test_what_is_no_aim_is_an_error_that_says_what_is(bad):
    with pytest.raises(StepError, match="Step 1: \"aim\" is an entity's name, a place in the view such as"):
        normalise([{"aim": bad}])


@pytest.mark.parametrize("bad", [
    "go", 3, [3], [{"set": []}], [{"set": {"throttle": "full"}}], [{"set": {"throttle": math.nan}}],
    [{"set": {"Bad Name": 1}}], [{"set": {}, "seconds": 0}], [{"seconds": -1}], [{"seconds": "3"}], [{"seconds": True}],
    [{"seconds": math.inf}], [{"seconds": 61}], [{"seconds": 50}] * 3, [{}] * 41, [{"throttle": 1, "seconds": 2}]])
def test_bad_shapes_are_errors_that_show_a_good_one(bad):
    with pytest.raises(StepError) as caught:
        normalise(bad)
    assert '"seconds": 3' in str(caught.value)


def sample(t, position, rotation=(0, 0, 0, 1), state="playing", **view):
    variables = view.pop("vars", {})
    return {"t": t, "state": state, "vars": variables,
            "entities": {"Car": {"position": list(position), "rotation": list(rotation), **view}}}


def result(*samples, **extra):
    return {"player": "Car", "samples": list(samples), "final": {"state": samples[-1]["state"]}, "stopped": "completed",
            "seconds": 5.0, "errors": [], **extra}


VEHICLE = {"Car": {"vehicle": {}}}


def test_a_healthy_drive_reads_as_one():
    facts = summarise(result(sample(0, (0, 0.5, 0), speed_kmh=0, grounded=True),
                             sample(2, (0, 0.5, 20), speed_kmh=60, grounded=True),
                             sample(5, (1, 0.5, 41), speed_kmh=80, grounded=True, vars={"score": 3, "time": 5}),
                             top_speed_kmh=96.2, events=[{"event": "collected"}] * 3), VEHICLE)
    assert facts == [
        "Car moved 41.0 m forward, from [0.0, 0.5, 0.0] to [1.0, 0.5, 41.0], top speed 96 km/h, "
        "80 km/h at the end",
        "Car is upright", "state: playing", "vars: score 0 -> 3", "collected: 3", "no errors"]


def test_direction_is_seen_from_the_car():
    half = math.sqrt(0.5)
    turned = (0, half, 0, half)  # +z now points at +x
    moves = {(10, 0, 0): "forward", (-10, 0, 0): "backward", (0, 0, -10): "to its left", (0, 0, 10): "to its right"}
    for place, word in moves.items():
        fact = summarise(result(sample(0, (0, 0, 0), turned), sample(1, place, turned)), VEHICLE)[0]
        assert f"10.0 m {word}," in fact
    backwards = {"Car": {"vehicle": {"forward": "-z"}}}
    assert "backward" in summarise(result(sample(0, (0, 0, 0)), sample(1, (0, 0, 9))), backwards)[0]
    assert "forward" not in summarise(result(sample(0, (0, 0, 0)), sample(1, (0, 0, 9))), {"Car": {"character": {}}})[0]


def test_a_jump_shows():
    facts = summarise(result(sample(0, (0, 1, 0)), sample(1, (0, 2.1, 1)), sample(2, (0, 0.9, 2))))
    assert "Car was at least 1.1 m up in the air on the way" in facts
    assert not any("in the air" in fact for fact in summarise(result(sample(0, (0, 1, 0)), sample(2, (0, 1.1, 2)))))


def test_what_went_wrong_is_said():
    still = summarise(result(sample(0, (1, 0, 0)), sample(5, (1, 0.05, 0))), VEHICLE)
    assert still[0] == "Car did not move (it stayed at [1.0, 0.1, 0.0])"
    fell = summarise(result(sample(0, (0, 1, 0), grounded=False), sample(5, (0, -80, 0), grounded=False)), VEHICLE)
    assert fell[0].startswith("Car did not move across the ground")
    assert any("went 81.0 m below where it started" in fact for fact in fell)
    respawned = summarise(result(sample(0, (0, 1, 0)), sample(3, (0, -29, 0)), sample(5, (0, 0, 0)),
                                 events=[{"event": "respawn"}]), VEHICLE)
    assert any("went 30.0 m below" in fact for fact in respawned) and "respawns: 1" in respawned
    assert "Car never touched the ground" in fell
    flipped = summarise(result(sample(0, (0, 1, 0)), sample(5, (0, 1, 5), (0, 0, 1, 0))), VEHICLE)
    assert "Car is upside down" in flipped
    side = summarise(result(sample(0, (0, 1, 0)), sample(5, (0, 1, 5), (0, 0, math.sqrt(0.5), math.sqrt(0.5)))), VEHICLE)
    assert "Car is tilted 90 degrees" in side
    lost = summarise(result(sample(0, (0, 1, 0)), sample(5, (None, 1, 5))), VEHICLE)
    assert "stopped being a number" in lost[0]
    broken = summarise(result(sample(0, (0, 1, 0)), sample(5, (0, 1, 5)), moved=[{"id": "Crate", "distance": None}]))
    assert any("Crate is not a number" in fact for fact in broken)
    warned = result(sample(0, (0, 0, 0)))
    warned["final"]["systems"] = {"physics": {"warnings": ['"Car": this dynamic body has no volume']}}
    assert 'Physics: "Car": this dynamic body has no volume' in summarise(warned)
    others = [{"id": "Coin", "distance": 0.15}, {"id": "Crate", "distance": 3.0}]
    assert "Also moved: Crate (3.0 m)" in summarise(result(sample(0, (0, 0, 0)), moved=others))
    errors = [{"message": "speed is not defined", "where": "Door.script"}, {"message": "x"}]
    assert summarise(result(sample(0, (0, 0, 0)), errors=errors))[-1] == \
        "2 errors; first: speed is not defined (in Door.script)"


def test_an_aim_that_could_not_work_is_said():
    def aimed(*aims, **systems):
        return summarise({"player": None, "samples": [], "errors": [], "aims": list(aims), "final": {"state": "playing", "systems": systems}})

    good = {"t": 1.25, "aim": "Duck_1", "x": 0.1, "y": 0.2, "visible": True, "under": "Duck_1"}
    assert not any("Duck_1" in fact for fact in aimed(good, {"t": 2, "aim": [0, 0], "visible": True, "under": None}))
    assert "Crate was in front of Duck_1 at 1.2 s, when the steps aimed at it" in aimed({**good, "under": "Crate"})
    assert any("Duck_1 was out of the picture or switched off" in fact for fact in aimed({**good, "visible": False, "under": None}))
    assert any("Nothing is drawn at the middle of Duck_1" in fact for fact in aimed({**good, "under": None}))
    assert "Nothing was called Duck_9 at 0.0 s, so the steps aimed at nothing" in aimed({"t": 0, "aim": "Duck_9", "missing": True})
    assert "last pick: Duck_1, 9.5 m away" in aimed(camera={"pick": {"entity": "Duck_1", "distance": 9.5}})
    assert "last pick: nothing" in aimed(camera={"pick": {"entity": None, "distance": None}})
    assert not any("pick" in fact for fact in aimed(camera={"mode": "fixed"})) and aimed(None, "x", {"aim": None})


def test_endings_and_missing_players():
    won = summarise(result(sample(0, (0, 0, 0)), sample(4, (0, 0, 30), state="won"), stopped="won", seconds=4.2, countdown=3.0))
    assert "The game was won after 4.2 s; later steps were not played" in won
    assert "A countdown held the controls for 3.0 s before the first step" in won
    assert "no player" in summarise({"player": None, "samples": [], "errors": []})[0]
    absent = {"t": 0, "state": "playing", "entities": {}}
    assert summarise(result(absent))[0] == "Car was not in the game while it was played"
    assert summarise({}) and summarise({"samples": [None], "player": "Car", "events": [None], "moved": [None]})
