# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Agent API: set the game up in the open scene.

Everything is stored on the scene and its objects, so it is saved with the
file, follows undo, and needs no build. The agent-facing reference with
examples is ``core/guide/authoring.md``. Main thread.
"""

from __future__ import annotations

from ..constants import MAX_SCRIPTS
from . import guide_topics, scene_records
from .document import MANAGED_KEYS, patch_document, patch_problems, read_document
from .entities import clear_entity, is_entity, merged, read_entity, write_entity
from .game_scripts import check_source, file_name, is_behaviour, name_of, registered_names, valid_name
from .params import GameError, agent_function, flag, names_list, text_value
from .players import shown_player
from .schema import check_camera, check_components, check_hud, check_input, check_rules

__all__ = [
    "guide", "game_status", "configure_game", "set_entities", "setup_vehicle", "setup_character",
    "setup_world", "add_marker", "write_script", "read_script", "delete_script", "list_scripts",
    "validate_game",
]

_LISTED_ENTITIES = 200


def _scene():
    import bpy

    return bpy.context.scene


@agent_function
def guide(topic: str = "") -> dict:
    """The engine reference: ``{ok, topic, text, topics}``."""
    return guide_topics.read_topic(text_value(topic))


@agent_function
def game_status() -> dict:
    """The game as it is now. Reads only: nothing is evaluated or built."""
    from .validation import validate

    scene = _scene()
    snapshot = scene_records.read(scene)
    document = snapshot["document"]
    entities = [{"object": record["name"], "tags": record["data"]["tags"],
                 "components": record["data"]["components"],
                 **({"active": False} if record["data"].get("active") is False else {})}
                for record in snapshot["records"]]
    return {
        "document": {key: value for key, value in document.items() if key not in MANAGED_KEYS},
        "player": shown_player(document, {record["name"]: record["data"] for record in snapshot["records"]}),
        "entities": entities[:_LISTED_ENTITIES], "entity_count": len(entities),
        "scripts": _script_rows(document["scripts"]), "validation": validate(snapshot),
        "build": _build_state(scene), "preview": _preview_state(), "publish": _publish_state(document),
    }


def _build_state(scene) -> dict | None:
    from . import build

    info = build.current(scene)
    if info is None:
        return None
    return {"build_id": info.build_id, "stale": info.stale(scene), "files": len(info.files),
            "bytes": sum(size for _name, size, _sha in info.files), "entities": info.entities}


def _preview_state() -> dict:
    try:
        from .api_preview import preview_state

        return preview_state()
    except Exception:  # noqa: BLE001 - another area; status must still answer
        return {"running": False, "url": None}


def _publish_state(document: dict) -> dict | None:
    record = document.get("publish") or {}
    return {key: record.get(key) for key in ("slug", "url")} if record.get("url") else None


@agent_function(takes_object=True)
def configure_game(patch: dict) -> dict:
    """Merge ``patch`` into the game document; ``null`` deletes a key.
    Returns the whole document without its scripts."""
    problems = patch_problems(patch)
    if problems:
        raise GameError("; ".join(problems) + ".")
    if "scripts" in patch:
        raise GameError("Scripts are not set here: use write_script and delete_script.")
    if "publish" in patch:
        raise GameError("The publish record is kept by the app: use start_game_publish or unpublish_game.")
    scene = _scene()
    unknown = [key for key in patch if key not in read_document(scene)]
    _types, actions = registered_names(read_document(scene)["scripts"])
    errors, warnings = [], []
    for key, check in (("rules", lambda rules: check_rules(rules, actions)), ("hud", check_hud), ("camera", check_camera),
                       ("input", check_input)):
        more = check({name: value for name, value in (patch.get(key) or {}).items() if value is not None})
        errors, warnings = errors + more[0], warnings + more[1]
    if errors:
        raise GameError("; ".join(errors) + ".")
    if unknown:
        warnings.append(f"Unknown keys kept as they are: {', '.join(unknown)}")
    document = patch_document(scene, patch)
    if patch.get("player") and patch["player"] not in {o.name for o in scene.objects if is_entity(read_entity(o))}:
        warnings.append(f"The player '{patch['player']}' is not an entity yet: run setup_vehicle or setup_character on it")
    return {"document": {key: value for key, value in document.items() if key not in MANAGED_KEYS},
            "warnings": warnings}


@agent_function(takes_object=True)
def set_entities(entities: list) -> dict:
    """Write components and tags on objects:
    ``[{"object", "components", "tags", "active", "replace"}]``.

    Props merge into what is there; a null prop goes back to its default, a
    null component is removed, ``"components": null`` clears the object.
    All or nothing: one bad item and none is written."""
    from . import mesh_access

    items = [entities] if isinstance(entities, dict) else entities
    if not isinstance(items, list) or not items:
        raise GameError("entities must be a list like [{\"object\": \"Crate\", \"components\": "
                        "{\"body\": {\"type\": \"dynamic\"}}}].")
    scene = _scene()
    types, actions = registered_names(read_document(scene)["scripts"])
    planned, warnings, errors = {}, [], []
    for item in items:
        if not isinstance(item, dict) or not (item.get("object") or item.get("name")):
            raise GameError("Each entity needs an \"object\" name.")
        obj = mesh_access.find_object(scene, item.get("object") or item.get("name"))
        before = planned[obj.name][1] if obj.name in planned else read_entity(obj)
        components = item.get("components", {})
        if components is None:
            planned[obj.name] = (obj, {})
            continue
        if not isinstance(components, dict):
            raise GameError(f"{obj.name}: components must be an object, e.g. {{\"body\": {{\"type\": \"static\"}}}}.")
        # Any other value would be stored as no props at all.
        errors += [f"{obj.name}.{kind} must be an object of props" for kind, props in components.items()
                   if not (props is None or isinstance(props, (dict, bool)))]
        tags = item.get("tags")
        if tags is not None:
            tags = names_list(tags, f"{obj.name}: tags")
        active = None if item.get("active") is None else flag(item["active"])
        after = merged(before, components=components, tags=tags, active=active, replace=flag(item.get("replace")))
        more = check_components(after["components"], obj.name, types, actions)
        errors, warnings = errors + more[0], warnings + more[1]
        planned[obj.name] = (obj, after)
    if errors:
        raise GameError("Nothing was changed. " + "; ".join(errors) + ".")
    written = []
    for name, (obj, data) in planned.items():
        if is_entity(data):
            written.append({"object": name, **write_entity(obj, data)})
        else:
            clear_entity(obj)
            written.append({"object": name, "components": {}, "tags": []})
    return {"entities": written, "warnings": warnings}


@agent_function
def setup_vehicle(object: str, wheels=None, front: str = "-Y", preset: str = "sport",  # noqa: A002
                  tune: dict = None, player: bool = True) -> dict:
    """Make a car model drivable (``vehicle_setup``)."""
    from .vehicle_setup import setup_vehicle as setup

    return setup(_scene(), object, wheels=wheels, front=front, preset=preset, tune=tune, player=flag(player, True))


@agent_function
def setup_character(object: str, player: bool = True, **options) -> dict:  # noqa: A002
    """Make a model walk: ``options`` are the ``character`` component's props."""
    from .world_setup import setup_character as setup

    return setup(_scene(), object, player=flag(player, True), options=options)


@agent_function
def setup_world(objects: list = None) -> dict:
    """Give the scenery static colliders. ``objects``: only these."""
    from .world_setup import setup_world as setup

    return setup(_scene(), names_list(objects, "objects"))


@agent_function
def add_marker(kind: str, name: str = "", location: list = None, size=None, rotation=None, **props) -> dict:
    """An Empty that is a spawn point, trigger, checkpoint, goal, hazard or
    collectible, in Blender metres and degrees."""
    from .markers import add_marker as add

    return add(_scene(), kind, name, location, size=size, rotation=rotation, props=props)


# -- scripts ------------------------------------------------------------------------


def _script_name(name) -> str:
    found = name_of(name)
    if found is None or not valid_name(found):
        raise GameError(f"'{name}' is not a script name: use a-z, 0-9 and _, starting with a letter, at most 40.")
    return found


def _script_rows(scripts: dict) -> list:
    return [{"name": name, "file": file_name(name), "bytes": len(source.encode("utf-8", "replace")),
             "kind": "entity" if is_behaviour(source) else "global"} for name, source in sorted(scripts.items())]


@agent_function(text=("source",))
def write_script(name: str, source: str) -> dict:
    """Store a game script (an ES module that imports only from ``mixar``)."""
    name = _script_name(name)
    errors, warnings = check_source(source)
    if errors:
        raise GameError(f"The script was not saved: {'; '.join(errors)}.")
    scene = _scene()
    scripts = read_document(scene)["scripts"]
    if name not in scripts and len(scripts) >= MAX_SCRIPTS:
        raise GameError(f"There are already {MAX_SCRIPTS} scripts; join some.")
    patch_document(scene, {"scripts": {name: source}})
    kind = "entity" if is_behaviour(source) else "global"
    note = (f"Give an entity {{\"script\": {{\"files\": [{{\"src\": \"{file_name(name)}\"}}]}}}} to run it."
            if kind == "entity" else "It runs once when the game loads.")
    return {"name": name, "file": file_name(name), "bytes": len(source.encode("utf-8")), "kind": kind,
            "replaced": name in scripts, "next": note, "warnings": warnings}


@agent_function
def read_script(name: str) -> dict:
    name = _script_name(name)
    scripts = read_document(_scene())["scripts"]
    if name not in scripts:
        raise GameError(f"There is no script '{name}'. Scripts: {', '.join(sorted(scripts)) or 'none'}.")
    return {"name": name, "source": scripts[name]}


@agent_function
def delete_script(name: str) -> dict:
    name, scene = _script_name(name), _scene()
    if name not in read_document(scene)["scripts"]:
        raise GameError(f"There is no script '{name}'.")
    patch_document(scene, {"scripts": {name: None}})
    users = []
    for obj in scene.objects:
        data = read_entity(obj)
        files = (data["components"].get("script") or {}).get("files") or []
        kept = [entry for entry in files if name_of(entry.get("src") if isinstance(entry, dict) else entry) != name]
        if len(kept) != len(files):
            if kept:
                data["components"]["script"]["files"] = kept
            else:
                data["components"].pop("script")
            write_entity(obj, data)
            users.append(obj.name)
    return {"name": name, "removed_from": users}


@agent_function
def list_scripts() -> dict:
    return {"scripts": _script_rows(read_document(_scene())["scripts"])}


@agent_function
def validate_game() -> dict:
    """``{ok, errors, warnings}`` without building. ``ok`` says the check ran;
    the game can be built when ``errors`` is empty."""
    from . import mesh_access
    from .validation import validate

    scene = _scene()
    mesh_access.object_mode()
    mesh_access.refresh()
    result = validate(scene_records.measure(scene, scene_records.read(scene)))
    return {**result, "ready": not result["errors"]}
