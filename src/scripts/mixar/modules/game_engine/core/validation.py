# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What is wrong with a game before it is built (pure; reads
``scene_records.read`` / ``measure`` output).

An error is something that cannot play: it stops a build. A warning is
something that will play badly, or that this client does not know. Each line
names the object and says what to do about it.
"""

from __future__ import annotations

from ..constants import (
    MAX_SCRIPTS, OBJECT_COLLIDER_TRIANGLE_WARNING, SCRIPT_NAME_PATTERN, TEXTURE_PIXELS_WARNING,
    TEXTURE_SIZE_WARNING, TRIANGLE_WARNING,
)
from .coords import decompose
from .entities import nearest_entity
from .game_scripts import check_source, entity_scripts, is_behaviour, name_of, registered_names, valid_name
from .manifest import classify, describe_kind, nearest_above, number_checkpoints, resolve_wheels
from .players import has_no_player, pick_player
from .schema import (
    COMPONENTS, OWN_BODY, SOUNDS, TARGET_ROLES, action_lists, action_targets, asset_files, check_camera, check_components,
    check_hud, check_input, check_rules, is_colour, suggestion,
)
from .wheel_names import is_wheel_name

_VEHICLE_LENGTH = (1.2, 14.0)
_CHARACTER_HEIGHT = (0.3, 4.0)
_SHOW = "show it (its eye and its camera icon in the Outliner, and its collection's)"
# Parts of the document whose text is only shown to the player.
_PROSE = ("title", "text", "message", "hint", "help", "label", "description")


class _Report:
    def __init__(self):
        self.errors, self.warnings = [], []

    def add(self, result) -> None:
        self.errors += result[0]
        self.warnings += result[1]


def validate(snapshot: dict) -> dict:
    """``{"errors": [...], "warnings": [...]}``. Checks that need a measured
    scene are left out when the snapshot has none (``game_status``)."""
    report = _Report()
    document = snapshot["document"]
    records = {record["name"]: record for record in snapshot["records"]}
    entities = {name: record["data"] for name, record in records.items()}
    kept, errors, warnings = classify(snapshot["records"])
    playing = {record["name"]: record["data"] for record in kept}
    report.add((errors, warnings))
    types, actions = _scripts(report, document, entities)
    for name, data in entities.items():
        report.add(check_components(data["components"], name, types, actions))
        _physics(report, name, records[name], snapshot.get("sizes", {}).get(name))
        for where, items in action_lists(data["components"]):
            _targets(report, f"{name}.{where}", items, records, nearest_above(name, snapshot["parents"], records))
    report.add(check_rules(document["rules"], actions))
    report.add(check_hud(document["hud"]))
    report.add(check_camera(document["camera"]))
    report.add(check_input(document["input"]))
    for key in ("on_win", "on_lose"):
        if isinstance(document["rules"].get(key), list):
            _targets(report, f"rules.{key}", document["rules"][key], records)
    _nesting(report, records, snapshot["parents"], playing)
    if has_no_player(document):
        _no_player(report, document, playing)
    else:
        _player(report, document, records, playing)
        _course(report, document["rules"], playing)
    _time(report, document["rules"])
    _document(report, document, records)
    _files(report, document, entities)
    _not_exported(report, snapshot, entities)
    if "meshes" in snapshot:
        _ground(report, snapshot.get("ground"))
        _budget(report, snapshot, entities)
    return {"errors": list(dict.fromkeys(report.errors)), "warnings": list(dict.fromkeys(report.warnings))}


def _hidden(record: dict) -> bool:
    """Not one of its meshes is shown, so there is nothing of it in the game."""
    return bool(record.get("hidden", not record["visible"]))


def _scripts(report, document: dict, entities: dict) -> tuple[set, set]:
    scripts = document["scripts"]
    if len(scripts) > MAX_SCRIPTS:
        report.errors.append(f"There are {len(scripts)} scripts; the limit is {MAX_SCRIPTS}.")
    for name, source in scripts.items():
        if not valid_name(name):
            report.errors.append(f"Script name '{name}' must match {SCRIPT_NAME_PATTERN}.")
        errors, warnings = check_source(source)
        report.errors += [f"Script '{name}': {line}." for line in errors]
        report.warnings += [f"Script '{name}': {line}." for line in warnings]
    used = set()
    for entity, data in entities.items():
        for entry in entity_scripts(data["components"]):
            name = name_of(entry.get("src"))
            if name is None or name not in scripts:
                report.errors.append(f"{entity} uses the script '{entry.get('src')}', which does not exist"
                                     f"{suggestion(name or '', scripts)}. Write it with write_script.")
                continue
            used.add(name)
            if not is_behaviour(scripts[name]):
                report.warnings.append(f"{entity} uses the script '{name}', whose default export does not look like a "
                                       "class: an entity's script exports default class extends Behaviour.")
    for name, source in scripts.items():
        if name not in used and is_behaviour(source):
            report.warnings.append(f"Script '{name}' exports a class but no entity uses it, so it never runs: give an "
                                   f"entity {{\"script\": {{\"files\": [{{\"src\": \"script_{name}.js\"}}]}}}}.")
    return registered_names(scripts)


def _physics(report, name: str, record: dict, measured: list | None) -> None:
    """``measured``: metres along the object's own axes, when the scene was."""
    components = record["data"]["components"]
    own = [kind for kind in OWN_BODY if kind in components]
    if len(own) > 1:
        report.errors.append(f"{name} is both a vehicle and a character: keep one.")
    if own and "body" in components:
        report.errors.append(f"{name} has a body beside its {own[0]}, which makes its own: remove the body "
                             "(set_entities with \"body\": null).")
    if own and own[0] == "vehicle":
        _vehicle(report, name, record, measured)
    elif own:
        _character(report, name, components["character"], measured)


def _vehicle(report, name: str, record: dict, measured: list | None) -> None:
    _place, _turn, scale = decompose(record["matrix"])
    low, high = min(map(abs, scale)), max(map(abs, scale))
    if high > 1.01 * max(low, 1e-9):
        # The engine turns a wheel inside the car's scale: an uneven one shears it.
        blocker = record.get("blocker")
        cure = f"setup_vehicle cannot apply it because {blocker}" if blocker else "run setup_vehicle on it again to apply it"
        report.errors.append(f"{name} has a scale of {', '.join(f'{v:.2f}' for v in scale)}, different on each axis: "
                             f"{cure}.")
    vehicle, problem = resolve_wheels(record["data"]["components"]["vehicle"], record.get("descendants", ()))
    if problem:
        report.errors.append(f"{name}: {problem}. Run setup_vehicle on it again.")
    elif not vehicle.get("wheels") and not vehicle.get("wheel_data") and len(
            [n for n in record.get("descendants", ()) if is_wheel_name(n)]) < 2:
        report.errors.append(f"{name} is a vehicle with no wheels set up: run setup_vehicle on it instead of writing "
                             "the component by hand.")
    size = vehicle.get("size") if isinstance(vehicle.get("size"), dict) else {}
    length = size.get("length")
    if measured:
        along = measured[0 if str(vehicle.get("forward") or "+z")[-1:] == "x" else 1]
        if isinstance(length, (int, float)) and abs(along - length) > 0.05 * length:
            report.warnings.append(f"{name} is {along:.2f} m long but was {length:.2f} m when it was set up, so its "
                                   "wheels and its body no longer fit: run setup_vehicle on it again.")
        length = along
    if isinstance(length, (int, float)) and not _VEHICLE_LENGTH[0] <= length <= _VEHICLE_LENGTH[1]:
        report.warnings.append(f"{name} is {length:.2f} m long: a car is about 4 m. Scale it and run setup_vehicle again.")


def _character(report, name: str, character: dict, measured: list | None) -> None:
    """Its scale is no problem: the engine moves it whole and its height and
    radius are metres of the world. They only have to fit what is seen."""
    height = character.get("height")
    if not isinstance(height, (int, float)) or isinstance(height, bool):
        height = None
    if measured and height and not 0.6 <= measured[2] / height <= 1.4:
        report.warnings.append(f"{name} is {measured[2]:.2f} m tall but its \"height\" is {height:.2f} m: run "
                               "setup_character on it again.")
    elif height is not None and not _CHARACTER_HEIGHT[0] <= height <= _CHARACTER_HEIGHT[1]:
        report.warnings.append(f"{name} is {height:.2f} m tall: a person is about 1.8 m. Scale it and run "
                               "setup_character again.")


def _nesting(report, records: dict, parents: dict, playing: dict) -> None:
    for name, record in records.items():
        above = nearest_above(name, parents, records)
        if name in playing and above is not None and above not in playing:
            report.warnings.append(f"{name} is under {above}, which is hidden and so not in the game: {name} will not "
                                   f"move or be switched off with it. {_or_inactive(above)}")
        body = record["data"]["components"].get("body")
        if body is None or body.get("sensor"):
            continue
        # A solid part of a car is a second body fighting the car's own.
        while above is not None:
            kinds = [k for k in OWN_BODY if k in records[above]["data"]["components"]]
            if kinds:
                report.errors.append(f"{name} has a body of its own but is part of the {kinds[0]} {above}: remove the "
                                     "body (set_entities with \"body\": null).")
                break
            above = nearest_above(above, parents, records)


def _or_inactive(name: str) -> str:
    return (f"To have {name} start switched off, {_SHOW} and set \"active\": false on it with set_entities; an action "
            "can switch it on.")


def _targets(report, where: str, items: list, records: dict, above: str | None = None) -> None:
    """``above``: the entity that ``"parent"`` means in this list."""
    for target, role in sorted(action_targets(items)):
        if role:
            if above is None:
                report.errors.append(f"{where} names \"parent\", but there is no entity above the one with this list: "
                                     "name the entity itself, or parent the object to one.")
        elif target in TARGET_ROLES and target not in records:
            report.errors.append(f"{where} names '{target}' where only an entity's name will do: the source of spawn, "
                                 "or the target of set_camera, which may also be \"player\".")
        elif target not in records:
            report.errors.append(f"{where} names '{target}', which is not in the game{suggestion(target, records)}. "
                                 "Give that object a component or a tag.")
        elif _hidden(records[target]):
            report.warnings.append(f"{where} names {target}, which is hidden and so not in the game: the action has "
                                   f"nothing to work on. {_or_inactive(target)}")


def _player(report, document: dict, records: dict, playing: dict) -> None:
    named = document.get("player")
    # Whom the game would be played with if everything were shown.
    meant = pick_player(document, {name: record["data"] for name, record in records.items()})
    player = pick_player(document, playing)
    if meant is not None and _hidden(records[meant]):
        report.errors.append(f"The player {meant} is hidden, so it is not in the game: {_SHOW}.")
        return
    if meant is not None and meant not in playing:
        return  # of a kind that is not exported: classify() says what to do
    if player is None:
        if named:
            report.errors.append(f"The player is '{named}', which is not in the game{suggestion(named, records)}: "
                                 "run setup_vehicle or setup_character on it.")
        else:
            report.errors.append("There is no player: run setup_vehicle or setup_character on an object, or set "
                                 "\"player\" with configure_game; or, for a game with nothing to drive or walk (a "
                                 "shooting gallery, a point-and-click), set \"player\": false.")
        return
    if named and named != player:
        report.warnings.append(f"The player '{named}' no longer exists; '{player}' is used.")
    others = [name for name, data in playing.items() if name != player for kind in OWN_BODY
              if kind in data["components"] and data["components"][kind].get("controls", "player") == "player"]
    if others:
        report.warnings.append(f"These also listen to the player's keys: {', '.join(others)}. Set their controls to 'none'.")


def _having(entities: dict, kind: str) -> list:
    return [name for name, data in entities.items() if kind in data["components"] and data.get("active") is not False]


def _no_player(report, document: dict, entities: dict) -> None:
    """``"player": false``: what then cannot be won, and what does nothing."""
    rules, camera = document["rules"], document["camera"]
    mode, none = rules.get("mode", "free"), "the game has no player (\"player\": false)"
    goals = [entities[name]["components"]["goal"] for name in _having(entities, "goal")]
    if mode in ("race", "time_trial"):
        report.errors.append(f"The mode is {mode}, whose checkpoints only a player can pass, but {none}: use the mode "
                             "free with a time_limit or a target_score, or name a player.")
    elif mode == "reach_goal" and all(_for_the_player(goal) for goal in goals):
        report.errors.append(f"The mode is reach_goal, but {none} to reach a goal: give one the \"filter\" of "
                             "what should reach it (a tag or an entity's name), or use the mode free.")
    elif mode == "collect" and not rules.get("target_score"):
        report.errors.append(f"The mode is collect, but {none} to collect anything: set a target_score that a script "
                             "or an action reaches, or use the mode free.")
    driven = [name for name, data in entities.items() for kind in OWN_BODY if kind in data["components"]
              and data["components"][kind].get("controls", "player") == "player"]
    if driven:
        report.warnings.append(f"These listen to the player's keys, but {none}: {', '.join(driven)}. Set their controls "
                               "to 'none', or name one as \"player\".")
    unused = [f"rules.{key}" for key in ("lives", "fall_y") if rules.get(key) not in (None, 0)]
    unused += [f"the spawn {name}" for name in _having(entities, "spawn")
               if entities[name]["components"]["spawn"].get("for") in (None, "", "player")]
    if unused:
        report.warnings.append(f"These do nothing, because {none}: {', '.join(unused)}.")
    if camera.get("target") == "player" or (camera.get("mode") in _FOLLOWING and not camera.get("target")):
        report.warnings.append(f"The camera is set to follow the player, but {none}: use the mode fixed with the "
                               "\"node\" of a camera, or orbit, or give it a \"target\".")
    waiting = [f"{name} ({kind})" for kind in ("trigger", "checkpoint", "goal", "collectible")
               for name in _having(entities, kind)
               if kind == "collectible" or _for_the_player(entities[name]["components"][kind])]
    if waiting:
        report.warnings.append(f"These wait for a player, but {none}: {', '.join(waiting[:8])}"
                               f"{' and more' if len(waiting) > 8 else ''}. Give a trigger or a goal another "
                               "\"filter\"; a collectible is only ever the player's.")
    acting = [f"{name}.{where}" for name, data in entities.items() for where, items in action_lists(data["components"])
              if _at_the_player(items)]
    acting += [f"rules.{key}" for key in ("on_win", "on_lose") if _at_the_player(rules.get(key))]
    if acting:
        report.warnings.append(f"These have an action whose target is \"player\", but {none}: {', '.join(acting)}.")


# Camera modes that need somebody to follow; the others also show a whole scene.
_FOLLOWING = ("chase", "third_person", "first_person")


def _for_the_player(props: dict) -> bool:
    return props.get("filter", "player") == "player"


def _at_the_player(items) -> bool:
    return any(isinstance(item, dict) and item.get("target") == "player"
               for item in (items if isinstance(items, list) else ()))


def _course(report, rules: dict, entities: dict) -> None:
    """What a player has to pass, reach or pick up."""
    mode = rules.get("mode", "free")
    checkpoints = _having(entities, "checkpoint")
    numbered = number_checkpoints(entities)
    indexes = sorted(numbered.get(n, entities[n]["components"]["checkpoint"].get("index")) or 0 for n in checkpoints)
    if mode in ("race", "time_trial"):
        # From start to a goal is a race too; laps need a line to cross.
        sprint = bool(_having(entities, "goal"))
        if 0 not in indexes and not sprint:
            report.errors.append(f"A {mode} needs a checkpoint with index 0, the start and finish line: "
                                 "add_marker(\"checkpoint\", \"Start\", [x, y, z], index=0).")
        elif len(set(indexes)) < 3 and not sprint:
            report.warnings.append(f"The {mode} has {len(set(indexes))} checkpoint(s): with fewer than 3 a player can "
                                   "cut the lap short by turning round.")
    if len(indexes) != len(set(indexes)):
        report.warnings.append("Two checkpoints have the same index.")
    if indexes and indexes != list(range(len(indexes))) and len(indexes) == len(set(indexes)):
        report.warnings.append(f"Checkpoint indexes are {', '.join(map(str, indexes))}: they should count 0, 1, 2, ...")
    if mode == "reach_goal" and not _having(entities, "goal"):
        report.errors.append("The mode is reach_goal but there is no goal: add_marker(\"goal\", \"Finish\", [x, y, z]).")
    if mode == "collect":
        coins = [entities[n]["components"]["collectible"] for n in _having(entities, "collectible")]
        if not coins and not rules.get("target_score"):
            report.errors.append("The mode is collect but there is nothing to collect: "
                                 "add_marker(\"collectible\", \"Coin\", [x, y, z]).")
        target = rules.get("target_score")
        worth = sum(c.get("value", 1) for c in coins if isinstance(c.get("value", 1), (int, float)))
        if coins and isinstance(target, (int, float)) and target > worth and not any(c.get("respawn") for c in coins):
            report.warnings.append(f"The target score is {target:g} but everything to collect is worth {worth:g}: "
                                   "it cannot be won.")


def _time(report, rules: dict) -> None:
    mode, ending = rules.get("mode", "free"), rules.get("on_time_up")
    if ending and not rules.get("time_limit"):
        report.warnings.append(f"rules.on_time_up is \"{ending}\" but there is no time_limit in seconds, so the time "
                               "never runs out.")
    if mode == "survive" and ending == "lose":
        report.errors.append("The mode is survive, which is won when the time runs out, but rules.on_time_up is "
                             "\"lose\": leave on_time_up out, or use another mode.")
    if mode == "survive" and not rules.get("time_limit"):
        report.errors.append("The mode is survive, which needs a time_limit in seconds.")


def _document(report, document: dict, records: dict) -> None:
    target = document["camera"].get("target")
    if target and target != "player" and target not in records:
        report.errors.append(f"camera.target is '{target}', which is not in the game{suggestion(target, records)}.")
    elif target in records and _hidden(records[target]):
        report.warnings.append(f"camera.target is {target}, which is hidden and so not in the game: {_SHOW}.")
    for key in ("background", "accent"):
        if document["theme"].get(key) is not None and not is_colour(document["theme"][key]):
            report.warnings.append(f"theme.{key} should be a colour like #7F9B78; the default is used.")


def _files(report, document: dict, entities: dict) -> None:
    """A game ships its scene, its scripts and the engine: nothing else can be
    in it, so a file named anywhere would be missing for the player."""
    found = []
    for key in ("settings", "camera", "hud", "theme", "screens"):
        section = {name: value for name, value in document[key].items() if name not in _PROSE}
        found += asset_files(section, key, entities)
    for name, data in entities.items():
        for kind, props in data["components"].items():
            known = COMPONENTS.get(kind, {})  # checked prop by prop already
            own = {key: value for key, value in props.items() if key not in known} if kind != "script" else {
                "files": [entry.get("props") or {} for entry in entity_scripts(data["components"])]}
            found += asset_files(own, f"{name}.{kind}", entities)
    for where, file in found:  # a guess: a prop of a script may only look like a file
        report.warnings.append(f"{where} names the file '{file}', but a game cannot ship sound, picture or model files of "
                             f"its own. Its sounds are the engine's: {', '.join(SOUNDS)}. Its pictures are the "
                             "materials of the scene.")


def _not_exported(report, snapshot: dict, entities: dict) -> None:
    if not snapshot["visible"]:
        report.warnings.append("The scene has no visible mesh: the game will only show markers.")
    left_out = [f"{name} ({describe_kind(kind)})" for name, kind in snapshot.get("unexported", ())
                if name not in entities]
    if left_out:
        report.warnings.append(f"Not in the game, because only meshes are exported: {', '.join(left_out[:8])}"
                               f"{' and more' if len(left_out) > 8 else ''}. Convert them to meshes to keep them.")


def _ground(report, ground: dict | None) -> None:
    if ground is None:
        return
    name = ground["player"]
    if ground["hit"] is None:
        report.errors.append(f"There is nothing under {name}: it would fall for ever. Put it above the ground.")
    elif not ground["solid"]:
        report.errors.append(f"{name} stands on '{ground['hit']}', which is not solid: run setup_world.")
    elif ground["drop"] > 5:
        report.warnings.append(f"{name} starts {ground['drop']:.1f} m above '{ground['hit']}' and will drop onto it.")
    elif ground["drop"] < -0.25:
        report.warnings.append(f"{name} starts {-ground['drop']:.2f} m inside '{ground['hit']}': lift it out.")


def _budget(report, snapshot: dict, entities: dict) -> None:
    meshes, parents = snapshot["meshes"], snapshot["parents"]
    total = sum(mesh["triangles"] for mesh in meshes.values())
    if total > TRIANGLE_WARNING:
        heavy = sorted(((mesh["triangles"], name) for name, mesh in meshes.items()), reverse=True)[:4]
        listed = ", ".join(f"{name} ({count:,})" for count, name in heavy)
        report.warnings.append(f"The scene has {total:,} triangles, slow in a browser. Heaviest: {listed}. "
                               "Decimate them.")
    exact = {}
    for name, mesh in meshes.items():
        owner = nearest_entity(name, parents, entities)
        body = entities[owner]["components"].get("body") if owner else None
        if body and body.get("type", "static") == "static" and body.get("collider", "auto") in ("auto", "mesh"):
            exact[owner] = exact.get(owner, 0) + mesh["triangles"]
    for owner, count in exact.items():
        if count > OBJECT_COLLIDER_TRIANGLE_WARNING:
            report.warnings.append(f"The exact collider of {owner} has {count:,} triangles: decimate it, or give it the "
                                   "collider 'box' or 'hull'.")
    images = snapshot.get("images") or {}
    large = [f"{name} ({w}x{h})" for name, (w, h) in images.items() if max(w, h) > TEXTURE_SIZE_WARNING]
    if large:
        report.warnings.append(f"Textures over {TEXTURE_SIZE_WARNING} px are slow to load: {', '.join(large[:5])}.")
    if sum(w * h for w, h in images.values()) > TEXTURE_PIXELS_WARNING:
        report.warnings.append(f"The {len(images)} textures together are heavy for a phone: use 2K or 1K ones.")
    boxes = [mesh for mesh in meshes.values() if mesh.get("lo")]
    if boxes:
        extent = max(max(m["hi"][i] for m in boxes) - min(m["lo"][i] for m in boxes) for i in (0, 1))
        if extent > 20_000 or extent < 2:
            report.warnings.append(f"The whole scene is {extent:,.1f} m across: check that it is at real-world scale "
                                   "(1 unit is 1 metre).")

