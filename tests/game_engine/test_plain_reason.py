# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What a person reads when a game cannot be played: never the engine's own
reason, which is written for the agent and stays exact for it."""

import re
import types

import game_fakes as fakes
import pytest
from test_game_agent_api import game  # noqa: F401 - fixture
from test_preview_render import play  # noqa: F401 - fixture

from mixar.modules.game_engine.core import agent_api, api_preview, bundle, plain_reason, schema

SENTENCES = [plain_reason.NOT_A_GAME, plain_reason.NO_PLAYER, plain_reason.UNFINISHED, plain_reason.NO_ENGINE,
             plain_reason.WENT_WRONG]


@pytest.fixture(autouse=True)
def no_preview_left():
    yield
    api_preview.stop_preview()


def told(scene, play):  # noqa: F811
    """Press Play Game in Browser; what the status bar says."""
    result, ((kind, said),) = play(scene)
    assert result == {"CANCELLED"} and kind == "WARNING"
    return said


def test_no_sentence_speaks_the_agents_language():
    for sentence in SENTENCES:
        assert not re.search(r"[a-z]_[a-z]|\(\)|[{}\"]|\bnull\b|\bfalse\b", sentence), sentence
        for name in (*agent_api.__all__, *schema.COMPONENTS):
            assert not re.search(rf"\b{name}\b", sentence), (name, sentence)


def test_a_scene_that_is_no_game(game, play):  # noqa: F811
    fakes.add_ground(game)
    assert told(game, play) == plain_reason.NOT_A_GAME
    precise = api_preview.preview_game()
    assert not precise["ok"] and "setup_vehicle" in precise["error"], "the agent still gets the reason"


def test_a_game_with_nobody_in_it_yet(game, play):  # noqa: F811
    fakes.add_ground(game)
    assert agent_api.setup_world()["ok"]
    assert told(game, play) == plain_reason.NO_PLAYER


def test_a_game_with_something_else_wrong(game, play):  # noqa: F811
    fakes.add_ground(game)
    assert agent_api.setup_world()["ok"] and agent_api.configure_game({"player": False, "rules": {"mode": "race"}})["ok"]
    assert told(game, play) == plain_reason.UNFINISHED
    fakes.add_car(game)
    assert agent_api.setup_vehicle("Car")["ok"]  # there is a player now, and still no checkpoint
    assert told(game, play) == plain_reason.UNFINISHED


def test_a_build_that_breaks(game, play, monkeypatch):  # noqa: F811
    fakes.add_ground(game)
    assert agent_api.setup_world()["ok"] and agent_api.configure_game({"player": False})["ok"]
    assert play(game)[0] == {"FINISHED"}, "nothing was wrong with it"
    monkeypatch.setattr(api_preview, "preview_game", lambda: {"ok": False, "error": "The export failed: disk full"})
    assert told(game, play) == plain_reason.WENT_WRONG
    monkeypatch.setattr(bundle, "runtime_directory", lambda: "/nowhere")
    assert told(game, play) == plain_reason.NO_ENGINE


@pytest.mark.parametrize("scene", [None, {}, types.SimpleNamespace(objects=None)])
@pytest.mark.parametrize("result", [None, {}, {"error": "x", "errors": ["y"]}])
def test_whatever_the_scene_holds_there_is_a_sentence(scene, result):
    assert plain_reason.why(scene, result) in SENTENCES
