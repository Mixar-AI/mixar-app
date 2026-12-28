# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The mouse aims and a click shoots, in the shipped runtime in a hidden browser:
the guide's own global script, a target on the move and a playtest that follows it.
Like the other whole builds it runs on request, with ``MIXAR_GAME_BROWSER=1``.
"""

import os

import game_fakes as fakes
import pytest
from test_game_build_in_browser import add_camera, playtest, scene  # noqa: F401  (`scene` is a fixture)
from test_game_guides import blocks

from mixar.modules.game_engine.core import agent_api

pytestmark = pytest.mark.skipif(os.environ.get("MIXAR_GAME_BROWSER") != "1", reason="set MIXAR_GAME_BROWSER=1")


def test_a_playtest_follows_a_moving_target_and_shoots_it(scene, tmp_path):  # noqa: F811
    add_camera(scene)
    for name, at in (("Duck", (-4, 14, 1)), ("Crate", (4, 10, 1)), ("Can", (0, 14, 5))):
        scene.add(fakes.Object(name, fakes.box_mesh((0, 0, 0), (1, 1, 1)), location=at))
    assert agent_api.set_entities([
        {"object": "Duck", "tags": ["target"], "components": {"mover": {"to": [8, 0, 0], "speed": 3}}},
        {"object": "Crate", "components": {"body": {}}},
        {"object": "Can", "tags": ["target"]},  # a tag is all that a target needs
    ])["ok"]
    assert agent_api.setup_world()["ok"]
    (gallery,) = [source for source in blocks("scripting", "js") if "registerSystem(Gallery)" in source]
    assert agent_api.write_script("gallery", gallery)["ok"]
    assert agent_api.configure_game({"title": "Ducks", "player": False, "input": {"pointer": "aim"},
                                     "camera": {"mode": "fixed", "node": "Camera"}, "rules": {"mode": "free"}})["ok"]

    fire, rest = {"set": {"fire": 1}, "seconds": 0.2}, {"set": {"fire": 0}, "seconds": 0.2}
    result, frame = playtest([
        {"aim": "Crate", **fire}, rest,                # a shot that hits what is no target
        {"aim": "Duck", "seconds": 1.5}, fire, rest,   # followed for a while, then shot where it is by then
        {"aim": "Can", **fire}, rest,
        {"aim": [0, 0.95], **fire},                    # over everything
    ], tmp_path)

    start, *_, last = result["samples"]
    assert (start["vars"].get("score", 0), last["vars"]["score"], last["vars"]["shots"]) == (0, 20, 4), result
    assert [aim["under"] for aim in result["aims"]] == ["Crate", "Duck", "Can", None]
    assert not any("is called" in line for line in result["warnings"]), result["warnings"]
    moved = next(move for move in result["moved"] if move["id"] == "Duck")
    assert moved["distance"] > 3, "the target did move while it was followed"
    camera, pointer = result["final"]["systems"]["camera"], result["final"]["systems"]["input"]["pointer"]
    assert camera["pick"]["entity"] is None and pointer == {"x": 0, "y": 0.95, "inside": True}
    assert "last pick: nothing" in result["summary"] and "no errors" in result["summary"]
    assert frame["ok"] and len(frame["base64"]) > 1000
