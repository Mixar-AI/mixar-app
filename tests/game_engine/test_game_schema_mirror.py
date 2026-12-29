# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``core/schema.py`` is a copy of what the engine registers. This reads the
engine's own source in Node and fails when one of the two changes alone. The
fix is in ``core/schema.py``, unless the engine dropped something by mistake."""

import json
import re
import subprocess

import pytest
from test_game_plays_in_node import NODE, RUNTIME
from test_game_plays_in_node import pytestmark as in_node

from mixar.modules.game_engine.core import schema, vehicle_setup, wheel_names

pytestmark = in_node
SRC = RUNTIME / "src"
# Everything the engine knows, as JSON. An action is a function: its source is read for the props it takes.
READ = """
const { defaultRegistry } = await import(SRC + 'index.js');
const load = (path) => import(SRC + path);
const defaults = {};
for (const [name, cls] of defaultRegistry.components) defaults[name] = cls.defaults || {};
const actions = {};
for (const [name, run] of defaultRegistry.actions) actions[name] = run.toString();
const { SHELLS, PRESETS } = await load('vehicle/tune.js');
const { coverName, innerName, wheelName } = await load('vehicle/names.js');
const { normalizeManifest } = await load('core/manifest.js');
const { MANIFEST_FORMAT } = await load('core/version.js');
const { DEFAULT_BINDINGS, normaliseBindings } = await load('input/bindings.js');
console.log(JSON.stringify({
  defaults, actions, shells: SHELLS, presets: Object.keys(PRESETS),
  rules: (await load('rules/rules.js')).RULE_DEFAULTS, camera: (await load('camera/camera.js')).MODES,
  states: (await load('character/animator.js')).STATES, sounds: Object.keys((await load('audio/synth.js')).SOUNDS),
  wheels: NAMES.map((name) => wheelName(name)), inner: NAMES.filter(innerName), covers: NAMES.filter(coverName),
  laps: LAPS.map(([mode, laps]) =>
    normalizeManifest({ format: MANIFEST_FORMAT, rules: { mode, laps } }).warnings.length > 0),
  bindings: DEFAULT_BINDINGS, source: Object.keys(normaliseBindings('KeyA')[0]), read: normaliseBindings.toString(),
}));
"""
NAMES = [
    "Wheel_1", "Wheel.FL", "wheelfl", "WheelFrontLeft", "Front Left Tyre", "tire.003", "Rim_2", "Hubcap", "hub.L", "whl_rr",
    "Wheels", "WHEEL", "Steering Wheel", "SteeringWheel", "WheelArch_FL", "wheel_well.L", "Spare Wheel", "Wheelhouse",
    "wheel base", "Fender_wheel", "Wheel Guard", "Wheelbarrow", "Body", "Trim", "Hubert", "Grim", "Entire", "Cylinder.001",
    "Wheel Cover", "Brake_Caliper_FL", "wheel_axle_front", "Front Axle", "Rims", "Hubcap.004", "SpareTyre", "wheel_r_l",
    "wheel_l_r",
    # Not a wheel, a wheel on it, and what goes round with one.
    "Wheel_Axle_F", "WheelAxles", "axle_2_wheel_l", "FrontAxle_Wheel_R", "Axle", "Wheelchair", "WheelChair", "Wheelchair_Wheel_FL",
    "wheelchair_wheel_axle", "Chair", "WheelBarrow", "wheelbarrow.001", "Wheelbarrow_wheel", "Wheel_Caliper_FL", "caliper_wheel_rr",
    "Wheel Calliper", "wheel_calipers", "Wheel_Cover_FL", "WheelCover.L", "wheelcover_rr", "Tire_Covers", "Hub_Cover_2", "Rim Cover",
    "Spare_Wheel_Cover", "SteeringWheelCover", "Wheel_Axle_Cover", "Axle_1_Wheel_Cover", "Engine_Cover", "Steering_Wheel_Rim",
]
# Every way to write a wheel and its place: with and without separators, in three orders.
NAMES += sorted({between.join(filter(None, order))
                 for between in ("", "_", " ") for kind in ("wheel", "Wheel", "tyre", "Rim", "hub", "whl", "Tires")
                 for end in ("", "front", "Rear", "back", "f", "r", "FL", "rb", "fwd")
                 for side in ("", "left", "Right", "R", "l")
                 for order in ((kind, end, side), (end, side, kind), (end, kind, side))} - set(NAMES))
LAPS = [(mode, laps) for mode in schema.RULE_MODES for laps in (-1, 0, 0.5, 1, 3, 999, 1000)]
# Read by the engine from a component, though no default declares it: a marker's volume, which Python writes as its body.
UNDECLARED = {"trigger": {"shape", "size"}, "checkpoint": {"shape", "size"}, "goal": {"shape", "size"},
              "hazard": {"shape", "size"}, "collectible": {"shape", "size"}}


@pytest.fixture(scope="module")
def engine():
    given = {"SRC": SRC.as_uri() + "/", "NAMES": NAMES, "LAPS": LAPS}
    code = "".join(f"const {name} = {json.dumps(value)};" for name, value in given.items()) + READ
    done = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def source(path):
    return (SRC / path).read_text(encoding="utf-8")


def words(text):
    return re.findall(r"'([^']*)'", text)


def constant(path, name):
    """The strings of ``const NAME = [...]`` in a source that does not export it."""
    found = re.search(rf"const {name} = \[(.*?)\]", source(path), re.S)
    assert found, f"{name} is no longer in {path}: point this test at where it went"
    return words(found[1])


def test_components_and_their_props(engine):
    assert set(schema.COMPONENTS) == set(engine["defaults"])
    for kind, defaults in engine["defaults"].items():
        assert set(schema.COMPONENTS[kind]) == set(defaults), kind


def test_every_default_of_the_engine_is_a_value_python_accepts(engine):
    for kind, defaults in engine["defaults"].items():
        for prop, value in defaults.items():
            errors, warnings = schema.check_components({kind: {prop: value}}, "X")
            assert not [line for line in errors if " needs " not in line] and not warnings, (kind, prop, value)


def test_a_prop_a_component_reads_is_one_it_declares(engine):
    """A prop with no default would be unknown here and work all the same."""
    declared = set().union(*map(set, engine["defaults"].values()))
    undeclared = set().union(*UNDECLARED.values())
    for path in SRC.glob("*/*.js"):
        text = path.read_text(encoding="utf-8")
        if "extends Component" not in text and "extends Zone" not in text:
            continue
        read = set(re.findall(r"this\.props\.(\w+)", text))
        for names in re.findall(r"const \{([^}]*)\} = this\.props\b", text):
            read |= {re.split(r"[:=]", name)[0].strip() for name in names.split(",") if name.strip()}
        assert read <= declared | undeclared, path.name


def test_actions_and_their_props(engine):
    assert set(schema.ACTION_NAMES) == set(engine["actions"])
    for name, code in engine["actions"].items():
        head = re.match(r"\w+\(game(?:, (\{.*?\}|\w+))?(?:, context)?\) \{", code)
        assert head, f"{name} is written another way: {code[:80]}"
        takes, rest = set(re.findall(r"\baction\.(\w+)", code)), False
        for part in (head[1] or "").strip("{} ").split(",") if (head[1] or "").startswith("{") else ():
            rest = rest or part.strip().startswith("...")
            takes.add(re.split(r"[:=]", part)[0].strip())
        takes -= {"do", ""} | {part for part in takes if part.startswith("...")}
        if re.search(r"argetOf\(game, action", code):
            takes.add("target")
        assert rest == (name in schema._OPEN_ACTIONS), name
        known = set(schema.ACTIONS_KNOWN[name])
        assert takes <= known and (rest or takes == known), (name, takes, known)


def test_what_an_action_cannot_do_without(engine):
    """An action the engine refuses with "needs a `prop`" is refused here."""
    for name, code in engine["actions"].items():
        for prop in re.findall(r"needs an? `(\w+)`", code):
            assert prop in schema.ACTION_NEEDS.get(name, ()), (name, prop)
    assert all(set(needs) <= set(schema.ACTIONS_KNOWN[name]) for name, needs in schema.ACTION_NEEDS.items())


def test_rules(engine):
    assert set(schema.RULES) == set(engine["rules"])
    assert schema.check_rules(engine["rules"]) == ([], [])
    assert list(schema.RULE_MODES) == constant("rules/rules.js", "MODES") == constant("core/manifest.js", "RULE_MODES")


def test_how_many_laps(engine):
    """An error here is a number the engine would replace with another."""
    here = [bool(schema.check_rules({"mode": mode, "laps": laps})[0]) for mode, laps in LAPS]
    assert dict(zip(LAPS, here)) == dict(zip(LAPS, engine["laps"])) and True in here and False in here


def test_names_from_a_list(engine):
    vehicle = schema.COMPONENTS["vehicle"]
    assert list(schema.ENGINE_CAMERA_MODES) == engine["camera"]
    assert list(schema.CHARACTER_STATES) == engine["states"]
    assert list(schema.SOUNDS) == engine["sounds"]
    assert list(vehicle["shell"]) == engine["shells"]
    assert set(vehicle["preset"]) == set(engine["presets"]) == set(vehicle_setup.PRESETS)
    axes = re.search(r"const AXES = \{(.*?)\};", source("vehicle/fit.js"), re.S)
    assert set(vehicle["forward"]) == set(words(axes[1]))


def test_input(engine):
    assert schema.check_input({"actions": engine["bindings"]}) == ([], [])
    assert set(engine["source"]) == {"keys", "buttons", "axes", "scale", "half"}
    samples = {"keys": "KeyH", "key": "KeyH", "half": True}
    for prop in re.findall(r"\bfrom\.(\w+)", engine["read"]):
        assert schema.check_input({"actions": {"horn": {"keys": "KeyH", prop: samples.get(prop, 1)}}})[0] == [], prop
    touch = source("input/touch.js")
    assert set(schema.TOUCH_LAYOUTS) == set(re.findall(r"layout(?::| [!=]==) '(\w+)'", touch))
    pointers = re.search(r"const POINTERS = \[(.*?)\]", source("core/manifest.js"))[1]
    assert list(schema.POINTER_MODES) == re.findall(r"'(\w+)'", pointers)
    assert f"settings.pointer === '{schema.POINTER_MODES[1]}'" in source("input/input.js")


def test_who_an_action_may_name():
    resolve = re.search(r"function resolveTarget\(.*?\n\}", source("gameplay/util.js"), re.S)[0]
    assert set(schema.TARGET_ROLES) == set(re.findall(r"'(\w+)'", resolve))


def test_colliders_and_movers():
    """These lists are nowhere in the engine: it compares with each name."""
    colliders, motion = source("physics/colliders.js"), source("gameplay/motion.js")
    for name in schema.COMPONENTS["body"]["collider"]:
        assert f"'{name}'" in colliders, name
    compared = set(re.findall(r"\b(?:kind|collider) [!=]== '(\w+)'", colliders))
    assert compared and compared <= set(schema.COMPONENTS["body"]["collider"])
    assert set(re.findall(r"\bmode [!=]== '(\w+)'", motion)) <= set(schema.COMPONENTS["mover"]["mode"])


def test_the_hud():
    plan = source("ui/format.js")
    built_in = set(constant("ui/hud.js", "BUILT_IN"))
    assert built_in == set(re.findall(r"pick\('(\w+)'", plan))
    read = built_in | set(re.findall(r"\bhud\.(\w+)", plan))
    assert set(schema.HUD) == read
    speeds = re.search(r"const SPEEDS = \{(.*?)\n?\};", plan, re.S)
    assert set(schema.SPEED_UNITS) == set(re.findall(r"(\w+): \{ factor", speeds[1]))
    assert set(schema.TIMERS) == set(re.findall(r"timer === '(\w+)'", plan))


def test_which_names_are_wheels_and_which_corner(engine):
    """Python leaves a car to the engine only when it will find every wheel."""
    here = [{"corner": wheel_names.corner_of(name)} if wheel_names.is_wheel_name(name) else None for name in NAMES]
    assert {n: w for n, w in zip(NAMES, here) if w} == {n: w for n, w in zip(NAMES, engine["wheels"]) if w}
    assert engine["inner"] == [name for name in NAMES if wheel_names.is_inner_name(name)]
    assert engine["covers"] == [name for name in NAMES if wheel_names.is_cover_name(name)]
    wheels = [wheel for wheel in here if wheel]
    assert len(wheels) > 2000 and len(NAMES) - len(wheels) > 20 and {w["corner"] for w in wheels} == {
        "fl", "fr", "rl", "rr", None}
