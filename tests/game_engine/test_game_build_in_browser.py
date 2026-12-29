# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A whole build, with the shipped runtime, played in a hidden browser: scene
data to manifest to folder to preview server to playtest. Only Blender's own
glTF exporter is stood in for. It starts a browser, so it runs on request:

    MIXAR_GAME_BROWSER=1 python -m pytest tests/game_engine/test_game_build_in_browser.py
"""

import json
import os
import struct
import time
from types import SimpleNamespace

import game_fakes as fakes
import numpy as np
import pytest
from test_game_guides import blocks, recipe, run
from test_game_plays_in_node import TURN, as_gltf

from mixar.modules.game_engine.core import agent_api, api_preview, build, workspace

pytestmark = pytest.mark.skipif(os.environ.get("MIXAR_GAME_BROWSER") != "1", reason="set MIXAR_GAME_BROWSER=1")


def write_glb(path, nodes):
    """``as_gltf`` nodes as a real, uncompressed GLB."""
    blob, views, accessors, meshes, out = b"", [], [], [], []
    order = [node["name"] for node in nodes]

    def store(values, kind, component, target, **extra):
        nonlocal blob
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": values.nbytes, "target": target})
        accessors.append({"bufferView": len(views) - 1, "componentType": component, "count": len(values), "type": kind, **extra})
        blob += values.tobytes()
        return len(accessors) - 1

    for node in nodes:
        entry = {"name": node["name"], "matrix": np.array(node["matrix"]).reshape(4, 4).T.reshape(-1).tolist()}
        children = [order.index(n["name"]) for n in nodes if n["parent"] == node["name"]]
        if children:
            entry["children"] = children
        if node["vertices"]:
            points = np.array(node["vertices"], dtype="<f4").reshape(-1, 3)[node["indices"]]  # flat shaded
            normals = np.repeat(np.cross(points[1::3] - points[::3], points[2::3] - points[::3]), 3, axis=0)
            normals = (normals / np.linalg.norm(normals, axis=1, keepdims=True)).astype("<f4")
            corners = {"POSITION": store(points, "VEC3", 5126, 34962, min=points.min(0).tolist(), max=points.max(0).tolist()),
                       "NORMAL": store(normals, "VEC3", 5126, 34962)}
            meshes.append({"primitives": [{"attributes": corners, "material": 0}]})
            entry["mesh"] = len(meshes) - 1
        if node.get("camera"):
            entry["camera"] = 0
        out.append(entry)
    head = json.dumps({
        "asset": {"version": "2.0"}, "scene": 0, "nodes": out, "meshes": meshes, "accessors": accessors,
        "scenes": [{"nodes": [i for i, n in enumerate(nodes) if n["parent"] is None]}],
        "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [0.6, 0.3, 0.2, 1], "metallicFactor": 0}}],
        "bufferViews": views, "buffers": [{"byteLength": len(blob)}],
        **({"cameras": [{"type": "perspective", "perspective": {"yfov": 0.7, "znear": 0.1, "zfar": 500}}]}
           if any(node.get("camera") for node in nodes) else {}),
    }).encode()
    head += b" " * (-len(head) % 4)
    with open(path, "wb") as handle:
        handle.write(struct.pack("<4sII", b"glTF", 2, 28 + len(head) + len(blob)))
        handle.write(struct.pack("<II", len(head), 0x4E4F534A) + head + struct.pack("<II", len(blob), 0x004E4942) + blob)


def cameras(scene):
    """A camera looks along its own -Z in Blender and in glTF alike, so only the world is turned."""
    return [{"name": obj.name, "parent": None, "matrix": (TURN @ obj.matrix_world.a).reshape(-1).tolist(),
             "vertices": [], "indices": [], "camera": True} for obj in scene.objects if obj.type == "CAMERA"]


@pytest.fixture
def scene(monkeypatch, tmp_path):
    """A scene with a ground, exported as a real file, in an app with nothing running."""
    from mixar.modules.web_publish.core import glb_export

    scene = fakes.Scene("Level")
    fakes.install(monkeypatch, scene)
    fakes.add_ground(scene, 200)
    workspace.set_base_dir(str(tmp_path / "games"))
    os.makedirs(tmp_path / "games")
    monkeypatch.setattr(glb_export, "export_glb", lambda path, *_a, **_k: write_glb(path, as_gltf(scene) + cameras(scene)) or {"success": True})
    # A mock's answer to "is a render running" is yes, and a playtest waits for renders.
    monkeypatch.setattr("mixar.modules.common.render_coordinator.core.busy", lambda: False)
    yield scene
    api_preview.shutdown()
    build._current.clear()
    workspace.set_base_dir(None)


def playtest(steps, tmp_path):
    """Build the game, play the steps in a hidden browser, and hand back the result and its last picture."""
    built = agent_api.build_game()
    assert built["ok"], built
    started = agent_api.start_playtest(steps, browser="headless")
    assert started["ok"] and started["build_id"] == built["build_id"], started
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = agent_api.playtest_status(started["playtest_id"])
        if status["status"] in ("done", "failed"):
            break
        time.sleep(0.25)
    print(json.dumps({k: v for k, v in (status.get("result") or status).items() if k in ("summary", "errors", "warnings", "backend", "state", "error")}, indent=1))
    assert status["status"] == "done", status
    result = status["result"]
    assert result["errors"] == [], result["errors"]
    assert str(tmp_path) not in json.dumps(status)
    return result, agent_api.playtest_frame(started["playtest_id"], result["frames"][-1]["name"])


def test_a_built_game_drives_in_a_browser(scene, tmp_path):
    fakes.add_car(scene)
    assert agent_api.setup_vehicle("Car")["ok"] and agent_api.setup_world()["ok"]
    agent_api.add_marker("collectible", "Coin", [0, -12, 0.8], value=5)
    agent_api.write_script("intro", "import { THREE } from 'mixar';\nexport default (game) => "
                                    "{ game.vars.set('ran', new THREE.Vector3(1, 2, 2).length()); };\n")
    agent_api.configure_game({"title": "Browser <Check> & \"Quotes\"", "theme": {"accent": "#ff8800"}})
    result, frame = playtest([{"set": {"throttle": 1}, "seconds": 3}], tmp_path)
    assert "no errors" in result["summary"] and any("forward" in line for line in result["summary"])
    assert result["samples"][-1]["vars"]["score"] == 5 and result["samples"][-1]["vars"]["ran"] == 3
    assert frame["ok"] and len(frame["base64"]) > 1000
    keep = os.environ.get("MIXAR_GAME_FRAME")
    if keep:
        import base64

        with open(keep, "wb") as handle:
            handle.write(base64.b64decode(frame["base64"]))


def add_camera(scene):
    camera = scene.add(fakes.Object("Camera", SimpleNamespace(type="PERSP", lens=50.0, animation_data=None, owners=set()), "CAMERA"))
    camera.matrix_basis = fakes.Matrix([[1, 0, 0, 0], [0, 0, -1, -6], [0, 1, 0, 2], [0, 0, 0, 1]])  # level, looking to +Y


COUNTER = """import { Behaviour } from 'mixar';
export default class Counter extends Behaviour {
	fixedUpdate() {
		if (this.input.pressed('fire')) this.game.vars.add('score', 1);
	}
}
"""


def test_a_timed_game_with_no_player_ends_on_its_score(scene, tmp_path):
    """Nobody to drive or walk: a fixed camera, a clock, and shots that count."""
    scene.add(fakes.Object("Duck", fakes.box_mesh((-1, -1, 0), (1, 1, 2)), location=(0, 8, 0)))
    add_camera(scene)
    assert agent_api.write_script("counter", COUNTER)["ok"]
    assert agent_api.set_entities([{"object": "Duck", "tags": ["target"], "components": {
        "mover": {"to": [3, 0, 0]}, "script": {"files": [{"src": "counter"}]}}}])["ok"]
    assert agent_api.setup_world()["ok"]
    assert agent_api.configure_game({"title": "Gallery", "player": False, "camera": {"mode": "fixed", "node": "Camera"},
                                     "rules": {"mode": "free", "time_limit": 3, "on_time_up": "win"}})["ok"]
    shot = [{"set": {"fire": 1}, "seconds": 0.2}, {"set": {"fire": 0}, "seconds": 0.2}]
    result, frame = playtest([*shot, *shot, {"seconds": 5}], tmp_path)
    last = result["samples"][-1]
    assert last["state"] == "won" and result["player"] is None, result
    assert (last["vars"]["score"], last["vars"]["best_score"]) == (2, 2)
    assert last["t"] == pytest.approx(3, abs=0.05), "the clock ended it"
    ended = [event for event in result["events"] if event["event"] == "state"][-1]
    assert (ended["state"], ended["message"], ended["reason"]) == ("won", "Time's up", "time")
    assert frame["ok"] and len(frame["base64"]) > 1000


def test_the_shooting_gallery_of_the_guide(scene, tmp_path):
    """The recipe and the playtest as the agent reads them: the mouse aims, a hit scores, a miss does not."""
    add_camera(scene)
    for name, at, size in (("Booth", (-2, 20, 0), 4), ("Duck_1", (-3, 14, 1), 1), ("Duck_2", (3, 14, 3), 1)):
        scene.add(fakes.Object(name, fakes.box_mesh((0, 0, 0), (size, 1, size)), location=at))
    run(recipe("Duck Stall"))
    (steps,) = [json.loads(example) for example in blocks("workflow", "json") if "Duck_1" in example]
    result, frame = playtest(steps, tmp_path)
    scores = [(sample["t"], sample["vars"]["score"]) for sample in result["samples"]]
    assert scores[0][1] == 0 and scores[-1][1] == 1, scores
    ended = [event for event in result["events"] if event["event"] == "state"][-1]
    assert (ended["message"], ended["t"]) == ("Time's up", pytest.approx(30, abs=0.05))
    assert result["samples"][-1]["vars"]["best_score"] == 1 and frame["ok"]
