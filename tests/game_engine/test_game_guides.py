# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The agent builds games from the guides, so what they show has to run. Every
``python``, ``json`` and ``js`` example of every topic goes through the agent
function it is written for, on a stand-in scene, with no error and no warning;
the driving recipes are played in the engine. (That the scripts and components
do what the text says is tested beside the engine: ``guide.test.mjs``.)"""

import json
import re
from types import SimpleNamespace

import game_fakes as fakes
import pytest
from test_game_plays_in_node import RUNTIME, play, pytestmark as in_node

from mixar.modules.game_engine.core import agent_api, guide_topics, playtest_steps, schema
from mixar.modules.game_engine.core.document import read_document
from mixar.modules.game_engine.core.vehicle_setup import PRESETS

TOPICS = guide_topics.topics()
DOCUMENT = {"title", "player", "settings", "camera", "rules", "hud", "screens", "theme", "input"}


def text(topic):
    return guide_topics.read_topic(topic)["text"]


def blocks(topic, language="python"):
    return re.findall(rf"```{language}\n(.*?)```", text(topic), re.S)


@pytest.fixture
def scene(monkeypatch):
    """A scene with every object the guides mention."""
    scene = fakes.Scene("Level")
    fakes.install(monkeypatch, scene)
    fakes.add_ground(scene, 400)
    fakes.add_car(scene)
    for name, at, size in (("Crate", (6, -20, 0), 1), ("Gem", (9, -9, 1), 0.5), ("Lift", (-12, -12, 0), 2),
                           ("Sign", (-9, 9, 0), 1), ("Bridge", (60, 60, 0), 9), ("Ramp", (30, 30, 0), 4)):
        scene.add(fakes.Object(name, fakes.box_mesh((0, 0, 0), (size, size, size)), location=at))
    for name, at, size in (("Booth", (0, 20, 0), 4), ("Duck_1", (-3, 17, 1), 1), ("Duck_2", (3, 17, 3), 1)):
        scene.add(fakes.Object(name, fakes.box_mesh((0, 0, 0), (size, 1, size)), location=at))
    for i, name in enumerate(("Arch", "Ball", "Door", "Fence", "Flag", "Guard", "Key", "Plank", "Rival", "Saw", "Siren",
                              "Slime", "Van", "Windmill")):
        scene.add(fakes.Object(name, fakes.box_mesh((0, 0, 0), (1, 1, 1)), location=(90, 3 * i, 0)))
    for name in ("Rival_Grid", "Zone"):
        scene.add(fakes.Object(name, location=(90, -9, 1)))
    scene.add(fakes.Object("Camera", SimpleNamespace(type="PERSP", lens=50.0, animation_data=None, owners=set()), "CAMERA"))
    scene.add(fakes.Object("Hero", fakes.box_mesh((-0.3, -0.2, 0), (0.3, 0.2, 1.8)), location=(-20, 0, 0)))
    return scene


def run(source):
    """Run a block; every call has to answer ``ok``. Returns the answers."""
    answers = []

    def call(name):
        def wrapper(*args, **kwargs):
            result = getattr(agent_api, name)(*args, **kwargs)
            assert result["ok"], (name, result)
            assert not [w for w in result.get("warnings", ()) if "nknown" in w or "gnored" in w], (name, result)
            answers.append((name, result))
            return result
        return wrapper

    exec(source, {name: call(name) for name in agent_api.__all__ if name != "build_game"} | {"build_game": lambda: None})  # noqa: S102
    return answers


def values(example):
    """What a ``json`` block holds: one value, one to a line, or a piece of an
    object (``"wheel_data": [...]``)."""
    example = example.strip()
    if example.startswith('"'):
        return [json.loads("{" + example + "}")]
    found, decoder = [], json.JSONDecoder()
    while example:
        value, end = decoder.raw_decode(example)
        found.append(value)
        example = example[end:].lstrip()
    return found


def take(value):
    """Hand an example to the function it is written for; the problems it has there."""
    items = value if isinstance(value, list) else [value]
    if all("object" in item for item in items):
        for item in items:  # a script it names
            for file in item["components"].get("script", {}).get("files", ()):
                assert agent_api.write_script(file["src"], "import { Behaviour } from 'mixar';\nexport default class extends Behaviour {}")["ok"]
        result = agent_api.set_entities(items)
    elif all("id" in item for item in items):  # entities as they are in a manifest
        return [p for item in items for found in schema.check_components(item["components"], item["id"]) for p in found]
    elif all(item.keys() & {"set", "aim"} for item in items):
        return playtest_steps.normalise(items)[1]
    elif "wheel_data" in value:
        return sum(schema.check_components({"vehicle": value}, "Car"), [])
    else:  # a patch, or the whole of `settings`
        result = agent_api.configure_game(value if DOCUMENT & set(value) else {"settings": value})
    return [*filter(None, [result.get("error")]), *result.get("warnings", ())]


def as_module(source):
    """A script as it is, or the lines of one inside the class they belong to."""
    if "export default" in source:
        return source
    body = source if source.startswith("fixedUpdate") else f"init() {{\n{source}}}"
    return f"import {{ Behaviour }} from 'mixar';\nexport default class extends Behaviour {{\n{body}}}\n"


@pytest.mark.parametrize("topic", TOPICS)
def test_every_example_is_accepted(scene, topic):
    for source in blocks(topic):
        assert run(source), source
    wrong = [(value, problems) for example in blocks(topic, "json") for value in values(example) if (problems := take(value))]
    for source in blocks(topic, "js"):
        result = agent_api.write_script("example", as_module(source))
        if not result["ok"] or result.get("warnings"):
            wrong.append((source, result))
    assert wrong == []


def test_the_topics_with_examples_have_them():
    """So that the test above does not pass by finding nothing."""
    count = {topic: sum(len(blocks(topic, language)) for language in ("python", "json", "js")) for topic in TOPICS}
    assert set(TOPICS) >= {"overview", "workflow", "authoring", "manifest", "scripting", "playtest", "gameplay", "rules",
                           "input", "camera", "physics", "vehicle", "character", "publish"}
    assert [topic for topic, n in count.items() if n == 0] == ["publish"]
    for topic in TOPICS:  # a block in a language nobody checks
        assert set(re.findall(r"^```(\w+)", text(topic), re.M)) <= {"python", "json", "js", "text"}, topic


@pytest.mark.parametrize("source", blocks("workflow") + blocks("overview"), ids=lambda s: re.search(r'title": "(.*?)"', s)[1])
def test_every_recipe_is_a_valid_game(scene, source):
    run(source)
    checked = agent_api.validate_game()
    assert checked["errors"] == [], checked


def recipe(title):
    return next(s for s in blocks("workflow") + blocks("overview") if f'"{title}"' in s)


@in_node
@pytest.mark.parametrize("title, seconds, expected", [
    ("Desert Dash", 8, {"state": "won", "collected": 2, "score": 20}),
    ("Coin Rush", 8, {"state": "won", "collected": 3, "score": 3}),
    ("Escape", 8, {"state": "won", "collected": 0}),
    ("Ring", 6, {"state": "playing", "collected": 0}),
    ("Sunday Drive", 4, {"state": "playing", "collected": 0}),
])
def test_the_driving_recipes_play_as_they_say(scene, tmp_path, title, seconds, expected):
    run(recipe(title))
    result = play(scene, tmp_path, seconds=seconds)
    assert result["state"] == expected["state"], result
    assert sum(name == "collected" for name, _ in result["events"]) == expected["collected"]
    assert result["vars"].get("score", 0) == expected.get("score", 0) and result["up"] > 0.95
    if title == "Ring":
        assert ["checkpoint", "Line"] in result["events"]
    if title == "Escape":
        assert ["checkpoint", "Halfway"] in result["events"]


@in_node
def test_the_players_start_faces_the_way_the_guide_says(scene, tmp_path):
    agent_api.setup_vehicle("Car")
    agent_api.setup_world()
    agent_api.add_marker("spawn", "Start", [100, 100, 0.3], rotation=90)
    result = play(scene, tmp_path)
    assert result["start"][:2] == pytest.approx([100, 100], abs=0.5)
    assert result["moved"][0] > 8 and abs(result["moved"][1]) < 1.5  # towards +X


def test_the_guides_name_everything_there_is():
    authoring = text("authoring")
    for name in (*schema.COMPONENTS, *schema.ACTION_NAMES, *PRESETS, *schema.MARKER_KINDS):
        assert f"`{name}`" in authoring, name
    everything = "\n".join(map(text, ("overview", "authoring", "workflow")))
    for name in agent_api.__all__:
        assert name in everything, name
    for mode in schema.RULE_MODES:
        assert f"`{mode}`" in text("workflow"), mode


def test_the_guides_are_served_whole_and_short():
    served = agent_api.guide()
    assert served["topic"] == "overview" and served["text"].startswith("# overview")
    assert served["topics"][:3] == ["overview", "workflow", "authoring"]
    listed = re.findall(r"^\| `([a-z]+)` \|", text("overview").split("## What to read")[1], re.M)
    assert sorted([*listed, "overview"]) == sorted(served["topics"])  # each topic once, and none that is not there
    for topic in TOPICS:
        assert len(text(topic).splitlines()) < 280
        for named in re.findall(r"[Tt]opics? `([a-z]+)`(?: (?:and|or) `([a-z]+)`)?", re.sub(r"\s+", " ", text(topic))):
            assert {*filter(None, named)} <= set(served["topics"]), (topic, named)


def test_no_guide_promises_a_file_of_the_games_own():
    for topic in TOPICS:
        words = re.sub(r"\s+", " ", text(topic))
        assert not re.search(r"sound file of the game|asset_|\"src\": \"[^\"]*\.(?!js)|\.(mp3|ogg|wav|png|jpe?g|webp)\b", words), topic
    for sound in schema.SOUNDS:
        assert f"`{sound}`" in text("scripting") and f"`{sound}`" in text("authoring"), sound


def test_the_events_a_playtest_reports():
    """The list in the guide is what the engine writes down, no more and no less."""
    source = (RUNTIME / "src" / "dev" / "report.js").read_text(encoding="utf-8")
    reported = {*re.findall(r"'(\w+)'", re.search(r"const EVENTS = \[(.*?)\]", source)[1]), *re.findall(r"game\.on\('(\w+)'", source)}
    row = next(line for line in text("playtest").splitlines() if line.startswith("| `events` |"))
    assert set(re.findall(r"`(\w+)`", row)) - {"events", "t"} == reported - {"error"}  # `errors` has a row of its own


def test_the_guides_name_every_setting():
    manifest = text("manifest")
    for name in (*schema.HUD, *schema.ENGINE_CAMERA_MODES):
        assert re.search(rf"`{name}[`:]", manifest), name
    for name in schema.RULES:
        assert re.search(rf'["`]{name}["`]', manifest) and f"`{name}`" in text("rules"), name
    table = text("authoring").split("## Components")[1].splitlines()
    for name, props in schema.COMPONENTS.items():
        row = next(line for line in table if line.startswith(f"| `{name}` |"))
        full = text({"body": "physics", "vehicle": "vehicle", "character": "character"}.get(name, "authoring"))
        known = row if full == text("authoring") else full
        # `src` of a sound is refused and `size` of a zone is written by `add_marker`.
        assert [prop for prop in props if not re.search(rf"[`\"]{prop}[`\"]", known) and prop not in ("src", "size")] == [], name


def test_configure_keeps_the_whole_document(scene):
    run(recipe("Desert Dash"))
    document = read_document(scene)
    assert document["rules"]["time_limit"] == 60 and document["title"] == "Desert Dash"
