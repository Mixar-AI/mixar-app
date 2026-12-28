# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The agent's authoring and build functions, end to end on a stand-in scene:
they always answer with a JSON-safe dict and never let a local path out."""

import json
import os
import struct
import sys
import time
import zipfile
from types import SimpleNamespace

import game_fakes as fakes
import numpy as np
import pytest
from test_game_bundle import make_runtime

from mixar.modules.common.render_coordinator import core as renders
from mixar.modules.game_engine.core import (
    agent_api, api_authoring, api_build, build, bundle, guide_topics, workspace,
)
from mixar.modules.game_engine.core.entities import DATA_KEY, read_entity


def write_glb(path, nodes, clips=()):
    body = json.dumps({"asset": {"version": "2.0"}, "nodes": [{"name": n} for n in nodes], "meshes": [{}],
                       "animations": [{"name": c} for c in clips]}).encode()
    body += b" " * (-len(body) % 4)
    with open(path, "wb") as handle:
        handle.write(struct.pack("<4sII", b"glTF", 2, 20 + len(body)) + struct.pack("<II", len(body), 0x4E4F534A) + body)


@pytest.fixture
def game(monkeypatch, tmp_path):
    """A stand-in scene, runtime, build folder and exporter, in an app with a
    window and nothing running (a bare mock answers yes to every flag)."""
    import bpy

    from mixar.modules.web_publish.core import glb_export

    scene = fakes.Scene("Desert")
    fakes.install(monkeypatch, scene)
    monkeypatch.setattr(bpy.app, "background", False)
    # Not through ``bpy.app``: an earlier test file may have left the coordinator another ``bpy`` than this one.
    monkeypatch.setattr(renders, "busy", lambda: False)
    runtime = make_runtime(tmp_path / "runtime")
    monkeypatch.setattr(bundle, "runtime_directory", lambda: runtime)
    workspace.set_base_dir(str(tmp_path / "games"))
    os.makedirs(tmp_path / "games")
    build._current.clear()
    scene.exports = []

    def export(path, meshes, include_animation=True, scene=None, **options):
        names = {o.name for o in meshes}
        for obj in meshes:
            while obj.parent is not None:
                obj = obj.parent
                names.add(obj.name)
        scene.exports.append(options)
        write_glb(path, sorted(names - scene.lost), ["Idle"])
        return {"success": True, "warning": None}

    scene.lost = set()
    monkeypatch.setattr(glb_export, "export_glb", export)
    yield scene
    build._current.clear()
    workspace.set_base_dir(None)


def drivable(scene):
    fakes.add_ground(scene)
    fakes.add_car(scene)
    assert agent_api.setup_vehicle("Car")["ok"] and agent_api.setup_world()["ok"]


def clean(value, tmp_path):
    text = json.dumps(value, allow_nan=False)
    assert str(tmp_path) not in text and os.path.expanduser("~") not in text
    return value


def test_a_driving_game_from_nothing_to_a_build(game, tmp_path):
    drivable(game)
    assert agent_api.add_marker("collectible", "Coin", [0, -20, 1])["ok"]
    assert agent_api.add_marker("goal", "Finish", [0, -80, 2.5])["ok"]
    assert agent_api.configure_game({"title": "Canyon Run", "rules": {"mode": "reach_goal"}})["ok"]
    assert agent_api.write_script("intro", "export default (game) => {};")["kind"] == "global"
    checked = clean(agent_api.validate_game(), tmp_path)
    assert checked["errors"] == [] and checked["ready"]
    result = clean(agent_api.build_game(), tmp_path)
    assert result["ok"] and result["player"] == "Car" and result["entities"] == 4 and result["warnings"] == []
    info = build.current()
    assert info.build_id == result["build_id"] and len(info.files) == result["files"]
    with open(os.path.join(info.folder, "game.json"), encoding="utf-8") as handle:
        manifest = json.load(handle)
    entities = {e["id"]: e for e in manifest["entities"]}
    assert entities["Car"]["node"] == "Car" and entities["Ground"]["components"]["body"] == {"type": "static", "collider": "mesh"}
    assert entities["Coin"]["transform"]["position"] == [0, 1, 20] and "node" not in entities["Coin"]
    assert manifest["scripts"] == ["script_intro.js"] and manifest["title"] == "Canyon Run"
    assert game.exports == [{"profile": "web_game", "via": "game_engine", "tool": "build_game", "destination": "game_engine"}]
    status = clean(agent_api.game_status(), tmp_path)
    assert status["build"]["build_id"] == info.build_id and status["build"]["stale"] is False
    assert status["entity_count"] == 4 and status["validation"]["errors"] == [] and status["publish"] is None
    assert "scripts" not in status["document"]


def test_a_game_with_no_player_from_nothing_to_a_build(game, tmp_path):
    """A shooting gallery: targets, a fixed camera, a clock, and nobody to drive."""
    fakes.add_ground(game)
    for i in range(2):
        game.add(fakes.Object(f"Duck_{i}", fakes.box_mesh((0, 0, 0), (1, 1, 1)), location=(3 * i, 9, 1)))
    game.add(fakes.Object("Camera", SimpleNamespace(type="PERSP", lens=50.0, animation_data=None, owners=set()), "CAMERA"))
    assert agent_api.game_status()["player"] is None
    assert agent_api.set_entities([{"object": f"Duck_{i}", "tags": ["target"], "components": {"mover": {"to": [4, 0, 0]}}}
                                   for i in range(2)])["ok"]
    assert agent_api.setup_world()["ok"]
    missing = agent_api.build_game()
    assert not missing["ok"] and "\"player\": false" in missing["errors"][0]
    assert agent_api.configure_game({"player": False, "camera": {"mode": "fixed", "node": "Camera"},
                                     "rules": {"time_limit": 30, "on_time_up": "win"}})["ok"]
    checked = clean(agent_api.validate_game(), tmp_path)
    assert (checked["errors"], checked["warnings"]) == ([], [])
    result = clean(agent_api.build_game(), tmp_path)
    assert result["ok"] and result["player"] is False
    with open(os.path.join(build.current().folder, "game.json"), encoding="utf-8") as handle:
        manifest = json.load(handle)
    assert manifest["player"] is None and manifest["rules"]["on_time_up"] == "win"
    status = clean(agent_api.game_status(), tmp_path)
    assert status["player"] is False and status["document"]["player"] is False and status["validation"]["errors"] == []
    # Somebody to drive after all: the setup makes them the player.
    fakes.add_car(game)
    assert agent_api.setup_vehicle("Car")["ok"] and agent_api.game_status()["player"] == "Car"
    assert agent_api.configure_game({"player": True})["ok"] is False


def test_a_stall_with_no_ground_is_only_a_warning_when_somebody_could_fall(game):
    game.add(fakes.Object("Booth", fakes.box_mesh((0, 0, 0), (4, 1, 3))))
    assert "large enough to be the ground" in agent_api.setup_world()["warnings"][0]
    agent_api.configure_game({"player": False})
    agent_api.set_entities([{"object": "Booth", "components": None}])
    again = agent_api.setup_world()
    assert (again["static"], again["warnings"]) == (1, [])


def test_a_build_goes_stale_and_is_made_again(game):
    drivable(game)
    info, result = build.ensure()
    assert result["ok"] and build.ensure()[0] is info and build.ensure()[1] == {"ok": True}
    agent_api.configure_game({"title": "New name"})
    assert info.stale(game) and build.ensure()[0].build_id != info.build_id
    info = build.current()
    game.objects.get("Ground").location = (0, 0, -1)
    assert info.stale(game)
    game.objects.get("Ground").location = (0, 0, 0)
    assert not info.stale(game)
    from mixar.modules.game_engine.core.document import patch_document
    patch_document(game, {"publish": {"url": "https://example.com"}})
    assert not info.stale(game)  # publishing does not change the game


def test_a_failed_build_keeps_the_last_good_one(game, tmp_path):
    drivable(game)
    good = agent_api.build_game()["build_id"]
    game.lost = {"Car"}
    result = clean(agent_api.build_game(), tmp_path)
    assert not result["ok"] and "no node called 'Car'" in result["errors"][0]
    assert build.current().build_id == good
    game.lost = set()
    agent_api.set_entities([{"object": "Car", "components": None}])
    result = agent_api.build_game()
    assert not result["ok"] and "The player is 'Car', which is not in the game" in result["error"]
    assert os.listdir(tmp_path / "games") == [good]  # nothing half made is left


def test_builds_belong_to_their_scene(game, monkeypatch):
    drivable(game)
    agent_api.build_game()
    other = fakes.Scene("Other", uid=8)
    assert build.current(other) is None and build.current(game) is not None
    game._name = "Renamed"
    assert build.current(game) is not None


def test_a_missing_runtime_and_a_failing_export(game, monkeypatch, tmp_path):
    from mixar.modules.web_publish.core import glb_export

    drivable(game)

    def refuse(*_args, **_options):
        raise glb_export.ExportError(f"Cannot write {tmp_path}/games/scene.glb")

    monkeypatch.setattr(glb_export, "export_glb", refuse)
    result = clean(agent_api.build_game(), tmp_path)
    assert not result["ok"] and "could not be exported" in result["error"]
    monkeypatch.setattr(bundle, "runtime_directory", lambda: str(tmp_path / "nowhere"))
    result = clean(agent_api.build_game(), tmp_path)
    assert not result["ok"] and "game engine's files are missing" in result["error"]


def test_a_clip_that_is_not_in_the_file(game):
    drivable(game)
    agent_api.set_entities([{"object": "Ground", "components": {"animation": {"clip": "Wave"}}}])
    assert any("'Wave'" in line and "It has: Idle" in line for line in agent_api.build_game()["warnings"])


def test_the_zip(game, monkeypatch, tmp_path):
    from mixar.modules.space_mixie_chat.core import agent_export

    drivable(game)
    agent_api.configure_game({"title": "Canyon / Run"})
    downloads = tmp_path / "downloads"
    monkeypatch.setattr(agent_export, "resolve_export_folder", lambda _kind: str(downloads))
    first, second = clean(agent_api.export_game_zip(), tmp_path), agent_api.export_game_zip()
    assert first["ok"] and first["folder"] == "downloads" and first["status"] == "writing"
    assert second["file"] != first["file"] and first["file"].endswith(".zip")
    until = time.monotonic() + 10
    while api_build._writing and time.monotonic() < until:
        time.sleep(0.01)
    api_build._tell()
    with zipfile.ZipFile(downloads / first["file"]) as archive:
        assert "index.html" in archive.namelist()


# -- authoring ----------------------------------------------------------------------


def test_configure_game(game):
    assert agent_api.configure_game({"patch": {"hud": {"speed": "mph"}}})["document"]["hud"] == {"speed": "mph"}
    for patch, words in (({"scripts": {"a": "x"}}, "write_script"), ({"publish": {"url": "x"}}, "start_game_publish"),
                         ({"rules": {"mode": "racing"}}, "use one of"), ({"rules": "race"}, "must be an object"),
                         ({"rules": {"laps": "3"}}, "rules.laps should be a number"), ({"hud": {"speed": "knots"}}, "kmh, mph, ms"),
                         ({"camera": {"mode": "drone"}}, "chase, third_person"),
                         ({"input": {"actions": {"horn": {"button": 3}}}}, "input.actions.horn should be a key"),
                         ({"input": {"touch": {"buttons": "jump"}}}, "input.touch should be"),
                         ({"input": {"pointer": "crosshair"}}, "input.pointer is 'crosshair'; use one of look, aim")):
        result = agent_api.configure_game(patch)
        assert not result["ok"] and words in result["error"]
    assert agent_api.configure_game({"input": {"pointer": "aim"}})["document"]["input"]["pointer"] == "aim"
    result = agent_api.configure_game({"player": "Nobody", "mood": "calm"})
    assert len(result["warnings"]) == 2 and result["document"]["player"] == "Nobody"


def test_set_entities_is_all_or_nothing(game):
    crate = game.add(fakes.Object("Crate", fakes.box_mesh((0, 0, 0), (1, 1, 1))))
    result = agent_api.set_entities({"entities": [{"object": "Crate", "components": {"body": {"type": "dynamic", "mass": 5}},
                                                   "tags": "box"}]})
    assert result["entities"] == [{"object": "Crate", "components": {"body": {"type": "dynamic", "mass": 5}}, "tags": ["box"]}]
    bad = agent_api.set_entities([{"object": "Crate", "components": {"spinner": {}}},
                                  {"object": "Crate", "components": {"bdy": {}}}])
    assert not bad["ok"] and "Nothing was changed" in bad["error"] and "did you mean 'body'" in bad["error"]
    for wrong, words in ((5, "mover must be an object of props"), ([1, 2, 3], "mover must be"), ({"to": "up"}, "[x, y, z]"),
                         ({"speed": 2}, "needs \"to\" or \"path\"")):
        bad = agent_api.set_entities([{"object": "Crate", "components": {"mover": wrong}}])
        assert not bad["ok"] and words in bad["error"], bad
    assert not {"spinner", "mover"} & set(read_entity(crate)["components"])
    assert agent_api.set_entities({"object": "Crate", "components": {"body": {"mass": None}}, "active": False})["ok"]
    assert read_entity(crate) == {"components": {"body": {"type": "dynamic"}}, "tags": ["box"], "active": False}
    agent_api.set_entities([{"object": "Crate", "components": None}])
    assert crate.props == {}


def test_scripts(game):
    door = "import { Behaviour } from 'mixar';\nexport default class Door extends Behaviour {}\n"
    saved = agent_api.write_script({"name": "script_door.js", "source": door})
    assert saved["name"] == "door" and saved["kind"] == "entity" and "script_door.js" in saved["next"]
    assert agent_api.read_script("door")["source"] == door
    game.add(fakes.Object("Gate", fakes.box_mesh((0, 0, 0), (1, 1, 1))))
    agent_api.set_entities([{"object": "Gate", "components": {"script": {"files": [{"src": "script_door.js"}]}}}])
    assert [row["name"] for row in agent_api.list_scripts()["scripts"]] == ["door"]
    assert agent_api.delete_script("door")["removed_from"] == ["Gate"]
    assert read_entity(game.objects.get("Gate"))["components"] == {}
    for call in (lambda: agent_api.write_script("Bad Name", door), lambda: agent_api.read_script("door"),
                 lambda: agent_api.write_script("x", "import 'three';\nexport default 1"),
                 lambda: agent_api.delete_script("door")):
        assert call()["ok"] is False
    # Source that looks like JSON stays text.
    assert "object" not in agent_api.write_script({"name": "a", "source": "{}"})["error"]


def test_markers(game):
    result = agent_api.add_marker({"kind": "checkpoint", "name": "Start", "location": [0, 5, 2], "size": [8, 1, 4],
                                   "rotation": 90})
    marker = game.objects.get("Start")
    assert result["components"]["checkpoint"] == {"index": 0} and marker.empty_display_type == 'CUBE'
    assert marker.matrix_basis.a[:3, 3].tolist() == [0, 5, 2] and abs(marker.matrix_basis.a[1, 0]) == pytest.approx(8)
    assert agent_api.add_marker("checkpoint", "Second", [0, 9, 2])["components"]["checkpoint"] == {"index": 1}
    again = agent_api.add_marker("checkpoint", "Start", [1, 5, 2])  # moves it, keeps its number
    assert again["object"] == "Start" and again["components"]["checkpoint"] == {"index": 0}
    marker[DATA_KEY] = json.dumps({"components": {"checkpoint": {"index": 0}, "mover": {}}, "tags": ["mine"]})
    agent_api.add_marker("checkpoint", "Start", [2, 5, 2])
    kept = read_entity(marker)
    assert "mover" in kept["components"] and kept["tags"] == ["mine"]
    # Another kind under that name, and one with no name, never touch what is there.
    before = marker[DATA_KEY], marker.matrix_basis.a.tolist()
    other = agent_api.add_marker("goal", "Start", [9, 9, 9])
    assert other["object"] == "Start.001" and "was taken" in other["warnings"][0]
    assert (marker[DATA_KEY], marker.matrix_basis.a.tolist()) == before
    first, second = (agent_api.add_marker("goal", "", [n, 0, 0]) for n in (1, 2))
    assert first["object"] != second["object"] and second["warnings"] == []
    fakes.add_ground(game)
    taken = agent_api.add_marker("spawn", "Ground", [0, 0, 0])
    assert taken["object"] == "Ground.001" and "was taken" in taken["warnings"][0]
    trigger = agent_api.add_marker("trigger", "Boost", [0, 0, 0], on_enter=[{"do": "message", "text": "Go"}], colour="red")
    assert trigger["components"]["trigger"]["on_enter"] and "Ignored 'colour'" in trigger["warnings"][0]
    pad = agent_api.add_marker("hazard", "Pad", [0, 0, 0], size=[4, 3, 0], rotation=30)  # flat is fine
    assert pad["size"] == [4, 3, 0.01] and pad["warnings"] == []
    for bad in ({"kind": "portal", "location": [0, 0, 0]}, {"kind": "goal"}, {"kind": "goal", "location": [0, 0]},
                {"kind": "goal", "location": [0, 0, 0], "size": 0},
                {"kind": "goal", "location": [0, 0, 0], "on_reach": [{"do": "wn"}]}):
        assert agent_api.add_marker(bad)["ok"] is False


def test_setup_world(game):
    fakes.add_ground(game)
    fakes.add_car(game)
    agent_api.setup_vehicle("Car")
    house = game.add(fakes.Object("House", fakes.box_mesh((10, 10, 0), (20, 20, 6))))
    game.add(fakes.Object("Door", fakes.box_mesh((10, 9, 0), (11, 10, 2)), parent=house))
    game.add(fakes.Object("Cloud", fakes.box_mesh((0, 0, 40), (9, 9, 43))))
    game.add(fakes.Object("Hidden", fakes.box_mesh((0, 0, 0), (1, 1, 1)))).hidden = True
    game.add(fakes.Object("Wire", fakes.Mesh([(0, 0, 0), (1, 0, 0)], [])))
    result = agent_api.setup_world()
    assert sorted(result["objects"]) == ["Ground", "House"] and result["collider_triangles"] == 2
    assert result["colliders"] == {"mesh": 1, "box": 1} and "body" not in read_entity(game.objects.get("Door"))["components"]
    assert {row["object"] for row in result["skipped"]} == {"Cloud", "Wire"}
    assert agent_api.setup_world()["static"] == 0  # nothing left to do
    assert agent_api.setup_world({"objects": ["Cloud"]})["objects"] == ["Cloud"]
    assert agent_api.setup_world(["Hidden"])["ok"] is False


def test_setup_character(game):
    fakes.add_ground(game)
    hero = game.add(fakes.Object("Hero", fakes.box_mesh((-0.3, -0.2, -0.9), (0.3, 0.2, 0.9)), location=(4, 4, 0.9)))
    result = agent_api.setup_character("Hero", speed=5, wings=2)
    assert result["ok"] and result["height"] == 1.8 and 0.25 <= result["radius"] <= 0.43
    assert result["component"]["speed"] == 5 and "wings" in result["warnings"][0]
    game.update()
    assert hero.matrix_world.a[:3, 3].tolist() == pytest.approx([4, 4, 0], abs=1e-6)  # the origin is at the feet now
    assert fakes.world_points(hero)[:, 2].min() == pytest.approx(0, abs=1e-6)
    assert agent_api.validate_game()["errors"] == ["Hero stands on 'Ground', which is not solid: run setup_world."]


def test_a_character_with_an_uneven_scale_is_built(game):
    """It used to be refused for ever: running ``setup_character`` again did not help."""
    fakes.add_ground(game)
    hero = game.add(fakes.Object("Hero", fakes.box_mesh((-0.3, -0.2, 0), (0.3, 0.2, 1.5))))
    agent_api.setup_character("Hero")
    agent_api.setup_world()
    hero.matrix_basis = fakes.Matrix(np.diag([1, 1, 1.2, 1]))
    assert agent_api.build_game()["ok"]
    result = agent_api.setup_character("Hero")
    assert result["height"] == pytest.approx(1.8) and result["warnings"] == []
    built = agent_api.build_game()
    assert built["ok"] and built["player"] == "Hero" and built["warnings"] == []


def test_the_guide(tmp_path):
    (tmp_path / "zebra.md").write_text("<!-- SPDX-License-Identifier: X -->\n<!-- two -->\n\n# Zebra\nBody <!-- kept -->\n")
    (tmp_path / "overview.md").write_text("# Overview\n")
    read = guide_topics.read_topic("Zebra.md", str(tmp_path))
    assert read == {"topic": "zebra", "text": "# Zebra\nBody <!-- kept -->\n", "topics": ["overview", "zebra"]}
    assert guide_topics.read_topic("", str(tmp_path))["topic"] == "overview"
    for bad in ("zebr", "../overview", "/etc/passwd"):
        answer = agent_api.guide(bad)
        assert answer["ok"] is False and "Topics:" in answer["error"]


@pytest.mark.parametrize("name", sorted({*api_authoring.__all__, *api_build.__all__}))
def test_nothing_ever_raises(name, monkeypatch, tmp_path):
    """Every function, in a broken app, with nonsense, gives a dict with ``ok``."""
    import bpy

    class Broken:
        def __getattr__(self, attribute):
            raise RuntimeError(f"lost {tmp_path}/{attribute}")

    monkeypatch.setattr(bpy, "context", Broken())
    function = getattr(agent_api, name)
    for args in ((), ({},), ({"nonsense": 1},), (None,), ("x",), (["x"],), (3, 4, 5, 6, 7, 8, 9)):
        result = clean(function(*args), tmp_path)
        assert isinstance(result, dict) and isinstance(result["ok"], bool)
        assert result["ok"] or isinstance(result["error"], str)


def test_the_shared_lists_know_the_game_tools():
    from mixar.modules.space_mixie_chat import constants
    from mixar.modules.space_mixie_chat.core import export_presets, render_gate

    tools = {"game_guide", "game_status", "game_playtest_status", "game_publish_status"}
    assert tools <= render_gate.READ_ONLY_TOOLS and tools <= constants.AGENT_UNDO_NEUTRAL_TOOLS
    assert "game_build" not in render_gate.READ_ONLY_TOOLS
    game = export_presets.preset_kwargs("web", "glb", "web_game")
    assert game == export_presets.preset_kwargs("web", "glb", "web_publish")
    assert game["export_draco_mesh_compression_level"] == 6 and game["export_image_format"] == "WEBP" and game["export_apply"]


def test_publish_to_web_keeps_its_own_spec():
    from mixar.modules.web_publish.core.glb_export import build_export_spec

    assert build_export_spec(["A"], True)["profile"] == "web_publish"
    spec = build_export_spec(["A"], True, profile="web_game", destination="game_engine")
    assert (spec["profile"], spec["destination"], spec["mesh_names"]) == ("web_game", "game_engine", ["A"])


def test_the_handshake_advertises_the_engine():
    path = os.path.join(os.path.dirname(sys.modules["mixar.modules.space_mixie_chat.constants"].__file__),
                        "core", "socket_connection.py")
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    assert "import CAPABILITY as GAME_ENGINE_CAPABILITY" in source and "\n                GAME_ENGINE_CAPABILITY,\n" in source
