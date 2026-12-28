# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Python mirror of the runtime's component, action, rule and HUD names
(section 5).

It exists to catch mistakes before a build, not to define behaviour: the
runtime owns the defaults. The runtime does not check most props, it plays
with whatever it is given, so everything it could not use is an error here: a
wrong name, a value of the wrong type, a prop that has to be there and is not.
Only a prop this file does not know is a warning.

``tests/game_engine/test_game_schema_mirror.py`` compares every table here with
``game_runtime/src`` and fails when one of them changes alone.
"""

from __future__ import annotations

import difflib
import re

# What a prop may be. Each is also the end of the sentence "<prop> should be ...".
NUMBER, BOOL, TEXT, OBJECT, LIST, ANY = (
    "a number", "true or false", "a string", "an object", "a list", "anything")
VECTOR, SIZE, POINTS = (
    "[x, y, z]", "[x, y, z] or one number", "a list of [x, y, z] points")
ENTITY, PLACE, ACTIONS = "an entity id", "[x, y, z] or an entity id", "a list of actions"
SOUND, NO_FILE = "the name of a built-in sound", "left out"
DAMAGE = "a number or \"respawn\""
WHEELS = "an object of wheel object names, e.g. {\"fl\": \"Wheel_FL\"}"
WHEEL_DATA = ("a list of two wheels or more, each {\"x\", \"y\", \"z\", \"radius\"} in numbers and "
              "\"front\" true or false")
CAR_SIZE = "an object of \"width\", \"height\" and \"length\", each a number of metres over 0"
CLIPS = "an object of clip names, e.g. {\"walk\": \"Walk\"}, with only idle, walk, run, jump and fall"
SCRIPT_FILES = "a list of scripts, e.g. [{\"src\": \"script_door.js\"}]"

# ``audio/synth.js``: every sound a game has. It ships no sound files of its own.
SOUNDS = ("pickup", "checkpoint", "win", "lose", "click", "countdown", "go", "hit", "thud", "crash")
CHARACTER_STATES = ("idle", "walk", "run", "jump", "fall")

COMPONENTS = {
    "body": {
        "type": ("static", "dynamic", "kinematic"),
        "collider": ("auto", "box", "sphere", "capsule", "cylinder", "hull", "mesh", "none"),
        "size": SIZE, "radius": NUMBER, "height": NUMBER, "mass": NUMBER, "density": NUMBER,
        "friction": NUMBER, "restitution": NUMBER, "linear_damping": NUMBER,
        "angular_damping": NUMBER, "gravity_scale": NUMBER, "lock_rotation": BOOL, "ccd": BOOL,
        "sensor": BOOL, "surface": TEXT,
    },
    "vehicle": {
        "controls": ("player", "none"), "wheels": WHEELS, "wheel_data": WHEEL_DATA,
        "size": CAR_SIZE, "forward": ("+x", "-x", "+y", "-y", "+z", "-z"),
        "preset": ("sport", "rally", "truck", "kart", "arcade"), "shell": ("car", "box"),
        "tune": OBJECT, "auto_flip": BOOL,
    },
    "character": {
        "controls": ("player", "none"), "height": NUMBER, "radius": NUMBER,
        "speed": NUMBER, "run_speed": NUMBER, "jump_height": NUMBER, "air_control": NUMBER,
        "turn_speed": NUMBER, "step_height": NUMBER, "slope_limit": NUMBER, "animations": CLIPS,
    },
    "trigger": {"on_enter": ACTIONS, "on_exit": ACTIONS, "once": BOOL, "filter": TEXT},
    "collectible": {"value": NUMBER, "var": TEXT, "spin": NUMBER, "bob": NUMBER, "sound": SOUND,
                    "respawn": NUMBER, "on_collect": ACTIONS},
    "checkpoint": {"index": NUMBER, "filter": TEXT},
    "goal": {"on_reach": ACTIONS, "filter": TEXT},
    "hazard": {"damage": DAMAGE, "on_hit": ACTIONS, "filter": TEXT},
    "spawn": {"for": TEXT},
    "mover": {"to": VECTOR, "path": POINTS, "speed": NUMBER,
              "mode": ("pingpong", "loop", "once"), "pause": NUMBER},
    "spinner": {"axis": VECTOR, "speed": NUMBER},
    "animation": {"clip": TEXT, "loop": BOOL, "autoplay": BOOL, "speed": NUMBER},
    "health": {"max": NUMBER, "var": TEXT, "on_zero": ACTIONS},
    "sound": {"name": SOUND, "src": NO_FILE, "loop": BOOL, "volume": NUMBER, "autoplay": BOOL,
              "spatial": BOOL},
    "script": {"files": SCRIPT_FILES},
}
# What a component cannot work without: one of each group.
COMPONENT_NEEDS = {
    "mover": (("to", "path"),), "sound": (("name",),), "script": (("files",),),
}
# These make their own rigid body: a ``body`` beside one fights with it.
OWN_BODY = ("vehicle", "character")
# Marker kinds (``add_marker``); all but ``spawn`` and ``collectible`` are volumes.
MARKER_KINDS = ("spawn", "checkpoint", "trigger", "goal", "hazard", "collectible")
VOLUME_KINDS = ("checkpoint", "trigger", "goal", "hazard")

RULE_MODES = ("free", "race", "time_trial", "collect", "reach_goal", "survive")
# What the end of ``time_limit`` is; left out, the mode decides.
TIME_UP = ("win", "lose")
RULES = {"mode": RULE_MODES, "laps": NUMBER, "time_limit": NUMBER, "target_score": NUMBER, "lives": NUMBER,
         "fall_y": NUMBER, "countdown": NUMBER, "on_time_up": TIME_UP, "var": TEXT, "on_win": ACTIONS,
         "on_lose": ACTIONS}
ENGINE_CAMERA_MODES = ("chase", "third_person", "first_person", "orbit", "top_down", "fixed")
# ``follow`` is the shell's word for "whatever suits the player".
CAMERA_MODES = (*ENGINE_CAMERA_MODES, "follow")

ACTIONS_KNOWN = {
    "add_score": {"value": NUMBER, "var": TEXT},
    "set_var": {"name": TEXT, "value": ANY},
    "add_var": {"name": TEXT, "value": NUMBER},
    "win": {"message": TEXT},
    "lose": {"message": TEXT},
    "respawn": {"target": ENTITY},
    "teleport": {"target": ENTITY, "to": PLACE},
    "message": {"text": TEXT, "seconds": NUMBER},
    "play_sound": {"name": SOUND, "volume": NUMBER, "rate": NUMBER},
    "set_active": {"target": ENTITY, "active": BOOL},
    "destroy": {"target": ENTITY},
    "spawn": {"source": ENTITY, "at": PLACE},
    "emit": {"event": TEXT, "data": ANY},
    "restart": {},
    "set_camera": {"mode": ENGINE_CAMERA_MODES, "target": ENTITY},
}
ACTION_NAMES = tuple(ACTIONS_KNOWN)
ACTION_NEEDS = {
    "set_var": ("name",), "add_var": ("name",), "teleport": ("to",), "message": ("text",),
    "play_sound": ("name",), "spawn": ("source",), "emit": ("event",), "set_camera": ("mode",),
}
# Takes any camera setting beside the ones above (topic ``camera``).
_OPEN_ACTIONS = ("set_camera",)
# Not ids: whoever plays that part when the action runs.
PARENT = "parent"  # the nearest entity above the one with the list
TARGET_ROLES = ("player", "self", "other", PARENT)

SPEED_UNITS = ("kmh", "mph", "ms")
TIMERS = ("up", "down")
TOUCH_LAYOUTS = ("vehicle", "stick", "none")
POINTER_MODES = ("look", "aim")
_SHOWN = "true or false"
_LABELS = "an object of labels, e.g. {\"fuel\": \"Fuel\"}"
_CONTROLS = "a list of {\"keys\": [\"W\"], \"does\": \"Drive\"}"
HUD = {
    "speed": f"{_SHOWN}, or one of {', '.join(SPEED_UNITS)}", "timer": f"{_SHOWN}, \"up\" or \"down\"",
    "lap": BOOL, "score": f"{_SHOWN}, a label, or an object of \"label\", \"var\" and \"target\"", "health": BOOL,
    "lives": BOOL, "waypoint": BOOL, "left": BOOL, "hint": f"{_SHOWN}, or a line of text",
    "vars": _LABELS, "controls": _CONTROLS,
}

_COLOUR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_FILE = re.compile(r"^\S[^\n]*\.(?:mp3|ogg|oga|wav|m4a|aac|flac|opus|webm|mp4|mov|png|jpe?g|webp|gif|svg|avif|bmp|tga|"
                   r"tiff?|hdr|exr|ktx2?|glb|gltf|fbx|obj|ttf|otf|woff2?)$", re.I)


def is_colour(value) -> bool:
    return isinstance(value, str) and bool(_COLOUR.match(value))


def is_asset_file(value) -> bool:
    """A sound, picture, model, film or font file: a game ships none of its own."""
    return isinstance(value, str) and bool(_FILE.match(value.split("?")[0].strip()))


def suggestion(name, known) -> str:
    """``" (did you mean 'x'?)"`` for a near miss, else ``""``."""
    close = difflib.get_close_matches(str(name), [str(k) for k in known], n=1, cutoff=0.6)
    return f" (did you mean '{close[0]}'?)" if close else ""


# -- values -------------------------------------------------------------------------


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_bool(value) -> bool:
    return isinstance(value, bool)


def _is_text(value) -> bool:
    return isinstance(value, str)


def _is_vector(value) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(_is_number(v) for v in value)


def _all_text(value) -> bool:
    return isinstance(value, dict) and all(isinstance(v, str) and v for v in value.values() if v is not None)


def _is_wheel(value) -> bool:
    return (isinstance(value, dict) and all(_is_number(value.get(key)) for key in ("x", "y", "z", "radius"))
            and value["radius"] > 0 and isinstance(value.get("front", False), bool))


def _is_car_size(value) -> bool:
    return (isinstance(value, dict) and set(value) <= {"width", "height", "length"}
            and all(_is_number(v) and v > 0 for v in value.values()))


def _is_control(value) -> bool:
    keys = value.get("keys") if isinstance(value, dict) else None
    return isinstance(value, dict) and _is_text(value.get("does")) and (
        _is_text(keys) or (isinstance(keys, list) and all(_is_text(key) for key in keys)))


def _is_binding(value) -> bool:
    """What drives an action: a key, an object of sources, or a list of those."""
    if isinstance(value, list):
        return all(_is_binding(item) and not isinstance(item, list) for item in value)
    if not isinstance(value, dict):
        return _is_text(value) and bool(value)
    def number(item):
        return isinstance(item, int) and not isinstance(item, bool) and item >= 0

    fits = {"keys": _is_text, "key": _is_text, "gamepadButton": number, "gamepadAxis": number}
    if not set(value) <= {*fits, "scale", "half"} or not set(value) & set(fits):
        return False
    if not _is_number(value.get("scale", 1)) or not _is_bool(value.get("half", False)):
        return False
    return all(fits[key](one) for key in set(value) & set(fits)
               for one in (value[key] if isinstance(value[key], list) else [value[key]]))


def _is_script(value) -> bool:
    return _is_text(value) or (isinstance(value, dict) and _is_text(value.get("src")))


def _is_score(value) -> bool:
    if isinstance(value, dict):
        return all(_is_number(v) if key == "target" else _is_text(v) for key, v in value.items())
    return isinstance(value, (bool, str))


_FITS = {
    ANY: lambda value: True, NUMBER: _is_number, BOOL: _is_bool, TEXT: _is_text, ENTITY: _is_text, SOUND: _is_text,
    OBJECT: lambda value: isinstance(value, dict), LIST: lambda value: isinstance(value, list),
    VECTOR: _is_vector, SIZE: lambda value: _is_number(value) or _is_vector(value),
    PLACE: lambda value: _is_text(value) or _is_vector(value),
    POINTS: lambda value: isinstance(value, list) and all(_is_vector(point) for point in value),
    DAMAGE: lambda value: _is_number(value) or value == "respawn",
    WHEELS: _all_text, CAR_SIZE: _is_car_size,
    WHEEL_DATA: lambda value: isinstance(value, list) and len(value) >= 2 and all(_is_wheel(w) for w in value),
    CLIPS: lambda value: _all_text(value) and set(value) <= set(CHARACTER_STATES),
    SCRIPT_FILES: lambda value: isinstance(value, list) and all(_is_script(entry) for entry in value),
    HUD["speed"]: lambda value: _is_bool(value) or value in SPEED_UNITS,
    HUD["timer"]: lambda value: _is_bool(value) or value in TIMERS,
    HUD["score"]: _is_score, HUD["hint"]: lambda value: isinstance(value, (bool, str)),
    _LABELS: lambda value: isinstance(value, dict),
    _CONTROLS: lambda value: isinstance(value, list) and all(_is_control(item) for item in value),
}


def _only_built_in() -> str:
    return f"a game has the engine's own sounds and no sound files: {', '.join(SOUNDS)}"


def _problem(label: str, rule, value) -> str:
    """Why ``value`` cannot be the prop ``label``; ``""`` when it can. None is
    always the runtime's default."""
    if value is None:
        return ""
    if rule == NO_FILE:
        return f"{label} is '{value}', but {_only_built_in()}. Use \"name\" instead" if value else ""
    if isinstance(rule, tuple):
        return "" if value in rule else f"{label} is '{value}'; use one of {', '.join(rule)}"
    if not _FITS[rule](value):
        return f"{label} should be {rule}"
    if rule == SOUND and value and value not in SOUNDS:
        return f"{label} is '{value}'{suggestion(value, SOUNDS)}, but {_only_built_in()}"
    return ""


def _missing(props: dict, needs) -> str:
    """The first group of ``needs`` that has nothing in ``props``, in words."""
    for group in needs:
        if all(props.get(name) in (None, "", [], {}) for name in group):
            return " or ".join(f"\"{name}\"" for name in group)
    return ""


# -- the tables against a game's data -------------------------------------------------


def check_actions(actions, where: str, extra_actions=()) -> tuple[list, list]:
    """``(errors, warnings)`` for an action list."""
    if not isinstance(actions, list):
        return [f"{where} must be a list of actions, e.g. [{{\"do\": \"win\"}}]"], []
    errors, warnings = [], []
    known = (*ACTION_NAMES, *extra_actions)
    for item in actions:
        name = item.get("do") if isinstance(item, dict) else None
        if not name or not isinstance(name, str):
            errors.append(f"{where}: each action is an object with a \"do\" name")
        elif name not in known:
            errors.append(f"{where}: unknown action '{name}'{suggestion(name, known)}")
        elif name in ACTIONS_KNOWN and name not in extra_actions:
            more = _check_action(name, item, f"{where}: {name}")
            errors += more[0]
            warnings += more[1]
    return errors, warnings


def _check_action(name: str, item: dict, label: str) -> tuple[list, list]:
    known, errors, warnings = ACTIONS_KNOWN[name], [], []
    missing = _missing(item, [(key,) for key in ACTION_NEEDS.get(name, ())])
    if missing:
        errors.append(f"{label} needs {missing}")
    for key, value in item.items():
        if key in known:
            errors.append(_problem(f"{label}.{key}", known[key], value))
        elif key != "do" and name not in _OPEN_ACTIONS:
            warnings.append(f"{label}: unknown prop '{key}'{suggestion(key, known)}")
    return [line for line in errors if line], warnings


def _check_table(values: dict, known: dict, label: str, word: str, extra_actions=()) -> tuple[list, list]:
    errors, warnings = [], []
    for name, value in values.items():
        rule = known.get(name)
        if rule is None:
            warnings.append(f"{label}: unknown {word} '{name}'{suggestion(name, known)}")
        elif rule == ACTIONS:
            if value is not None:
                more = check_actions(value, f"{label}.{name}", extra_actions)
                errors += more[0]
                warnings += more[1]
        else:
            errors.append(_problem(f"{label}.{name}", rule, value))
    return [line for line in errors if line], warnings


def check_components(components, where: str, extra_types=(), extra_actions=()) -> tuple[list, list]:
    """``(errors, warnings)`` for one entity's components. ``extra_types`` and
    ``extra_actions`` are the ones the game's own scripts register."""
    errors, warnings = [], []
    if not isinstance(components, dict):
        return [f"{where}: components must be an object, e.g. {{\"body\": {{\"type\": \"static\"}}}}"], []
    for kind, props in components.items():
        label = f"{where}.{kind}"
        if kind not in COMPONENTS:
            if kind not in extra_types:
                errors.append(f"{where}: unknown component '{kind}'{suggestion(kind, COMPONENTS)}")
            continue
        if not isinstance(props, dict):
            errors.append(f"{label} must be an object of props")
            continue
        missing = _missing(props, COMPONENT_NEEDS.get(kind, ()))
        if missing and not props.get("src"):  # a sound file is refused below
            example = f": {SCRIPT_FILES}" if kind == "script" else ""
            errors.append(f"{label} needs {missing}{example}")
        more = _check_table(props, COMPONENTS[kind], label, "prop", extra_actions)
        errors += more[0]
        warnings += more[1]
    return errors, warnings


def check_rules(rules, extra_actions=()) -> tuple[list, list]:
    errors, warnings = _check_table(rules, RULES, "rules", "key", extra_actions)
    laps, race = rules.get("laps"), rules.get("mode") == "race"
    if _is_number(laps) and not int(race) <= laps <= 999:
        errors.append(f"rules.laps is {laps:g}; a race has 1 to 999. For laps without end use the mode time_trial; "
                      "for a race from A to B add a goal and leave laps out" if race else
                      f"rules.laps is {laps:g}; use 1 to 999, or 0 in a time_trial for laps until its time_limit")
    return errors, warnings


def check_hud(hud) -> tuple[list, list]:
    return _check_table(hud, HUD, "hud", "key")


def check_camera(camera) -> tuple[list, list]:
    """The mode names of the ``camera`` section; the engine checks its numbers."""
    errors = []
    if camera.get("mode"):
        errors.append(_problem("camera.mode", CAMERA_MODES, camera["mode"]))
    modes = camera.get("modes")
    if modes is not None and not (isinstance(modes, list) and all(mode in ENGINE_CAMERA_MODES for mode in modes)):
        errors.append(f"camera.modes should be a list of {', '.join(ENGINE_CAMERA_MODES)}")
    return [line for line in errors if line], []


def check_input(value) -> tuple[list, list]:
    """The ``input`` section: the engine drops a wrong binding without a word,
    and the action never happens."""
    problem = _problem("input.pointer", POINTER_MODES, value.get("pointer"))
    if problem:
        return [problem], []
    actions, touch = value.get("actions"), value.get("touch")
    buttons = touch.get("buttons") if isinstance(touch, dict) else None
    if not (touch is None or isinstance(touch, (bool, dict))) or (
            isinstance(touch, dict) and touch.get("layout") not in (None, *TOUCH_LAYOUTS)) or not (
            buttons is None or (isinstance(buttons, list) and all(_is_text(name) for name in buttons))):
        return ["input.touch should be false, or an object with \"layout\" ("
                f"{', '.join(TOUCH_LAYOUTS)}) and \"buttons\", a list of actions"], []
    if actions is not None and not isinstance(actions, dict):
        return ["input.actions should be an object of actions, e.g. {\"horn\": \"KeyH\"}"], []
    return [f"input.actions.{name} should be a key such as \"KeyH\", an object of \"keys\", \"gamepadButton\", "
            "\"gamepadAxis\", \"scale\" and \"half\", or a list of those"
            for name, binding in (actions or {}).items() if binding is not None and not _is_binding(binding)], []


def action_lists(components: dict):
    """Every ``(component.prop, list)`` of actions on an entity."""
    for kind, props in (components or {}).items():
        for name, rule in COMPONENTS.get(kind, {}).items():
            if rule == ACTIONS and isinstance(props, dict) and isinstance(props.get(name), list):
                yield f"{kind}.{name}", props[name]


def action_targets(actions) -> set:
    """What an action list needs to find, as ``(name, role)``: entity ids, and
    ``PARENT`` with ``role`` true where the engine takes it. An action a script
    registers has props of its own, which name whatever they like."""
    found = set()
    for item in actions or ():
        name = item.get("do") if isinstance(item, dict) else None
        for key, rule in ACTIONS_KNOWN.get(name if isinstance(name, str) else None, {}).items():
            value = item.get(key)
            if rule not in (ENTITY, PLACE) or not isinstance(value, str) or not value:
                continue
            # The camera is not told who set it off, and a copy is made of an entity by its name.
            roles = ("player",) if name == "set_camera" else () if key == "source" else TARGET_ROLES
            if value == PARENT or value not in roles:
                found.add((value, value in roles))
    return found


def asset_files(value, where: str, known=()) -> list:
    """``[(where, file name)]`` for every value that names a file; ``known`` are
    object names, which may look like one."""
    if isinstance(value, dict):
        return [found for key, item in value.items() for found in asset_files(item, f"{where}.{key}", known)]
    if isinstance(value, list):
        return [found for item in value for found in asset_files(item, where, known)]
    return [(where, value)] if is_asset_file(value) and value not in known else []
