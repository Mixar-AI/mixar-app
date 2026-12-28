# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""One schema authority for local relay, MCP, and QA callers."""

from ..constants import UIError


def obj(properties=None, required=()):
    return {"type": "object", "properties": properties or {},
            "required": list(required), "additionalProperties": False}


TOKEN = {"type": "string", "minLength": 1, "maxLength": 128}
TEXT = {"type": "string", "maxLength": 4096, "pattern": r"^[^\x00-\x09\x0b-\x1f\x7f\ud800-\udfff]*$"}
BOOL = {"type": "boolean"}
QUERY = obj({key: TEXT for key in (
    "text", "op", "prop", "surface", "area_type", "region_type", "panel", "value")})
POINT = {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1},
         "minItems": 2, "maxItems": 2}
MODS = obj({key: BOOL for key in ("shift", "ctrl", "alt", "oskey")})
_base = {"context": TOKEN, "target": TOKEN}


def action(name, props=None, required=()):
    return obj({**_base, "action": {"const": name}, **(props or {})},
               ("context", "target", "action", *required))


SCHEMAS = {
    "mixar_ui_context": obj({"release": BOOL, "instance": TOKEN, "session": TOKEN}),
    "mixar_ui_observe": obj({"query": QUERY, "image": BOOL, "window": TOKEN,
                             "limit": {"type": "integer", "minimum": 1, "maximum": 200}}),
    "mixar_ui_act": {"type": "object", "oneOf": [
        action("click", {"double": BOOL, "modifiers": MODS}),
        action("set_text", {"text": TEXT, "enter": BOOL}, ("text",)),
        action("choose", {"item": TEXT}, ("item",)),
        action("press", {"key": {"type": "string", "pattern": "^[A-Z][A-Z_0-9]{0,31}$"},
                         "modifiers": MODS}, ("key",)),
        action("scroll", {"steps": {"type": "integer", "minimum": -20, "maximum": 20}}, ("steps",)),
        action("gesture", {"points": {"type": "array", "items": POINT,
                                       "minItems": 2, "maxItems": 256},
                           "button": {"enum": ["LEFTMOUSE", "MIDDLEMOUSE", "RIGHTMOUSE"]},
                           "modifiers": MODS,
                           "duration": {"type": "number", "minimum": 0.05, "maximum": 5}}, ("points",)),
    ]},
    "mixar_ui_wait": obj({"query": QUERY, "present": BOOL,
                           "timeout": {"type": "number", "minimum": 0, "maximum": 30}}, ("query",)),
    "mixar_ui_call_status": obj({"call_id": TOKEN}, ("call_id",)),
    "mixar_scenes": obj({}),
    "mixar_scene_new": obj({"name": {"type": "string", "minLength": 1, "maxLength": 63,
                                     "pattern": r"^[^\x00-\x1f\x7f]*$"}}),
    "mixar_scene_switch": obj({"session": TOKEN}, ("session",)),
    "mixar_scene_close": obj({"session": TOKEN, "contents": {"enum": ["refuse", "discard"]}}, ("session",)),
    "mixar_projects": obj({}),
    "mixar_project_open": obj({"project": {"type": "string", "pattern": "^[0-9a-f]{16}$"},
                               "unsaved": {"enum": ["refuse", "save", "discard"], "default": "refuse"}},
                              ("project",)),
}
READ_ONLY = {"mixar_ui_observe", "mixar_ui_wait", "mixar_ui_call_status", "mixar_scenes", "mixar_projects"}
#: Native interface input: offered only while the user has opted in.
UI_INPUT = {"mixar_ui_observe", "mixar_ui_act", "mixar_ui_wait"}
#: The input that acts on the app (clicks, typing, keys); the rest only read it.
UI_ACTIONS = UI_INPUT - READ_ONLY
#: Native input can replace field values or activate destructive commands.
DESTRUCTIVE = {"mixar_ui_act", "mixar_project_open", "mixar_scene_close"}
DOMAINS = {name: ("scenes" if name.startswith(("mixar_scene", "mixar_project")) else "ui") for name in SCHEMAS}
#: What an AI app shows for each tool (MCP ``title``, also ``annotations.title``):
#: sentence case, at most 40 characters. The backend titles its own tools.
TITLES = {
    "mixar_ui_context": "Manage the connection to Mixar",
    "mixar_ui_observe": "Observe Mixar's interface",
    "mixar_ui_act": "Operate Mixar's interface",
    "mixar_ui_wait": "Wait for Mixar's interface to change",
    "mixar_ui_call_status": "Check an interface action's outcome",
    "mixar_scenes": "List scene tabs",
    "mixar_scene_new": "Open a new scene tab",
    "mixar_scene_switch": "Switch to a scene tab",
    "mixar_scene_close": "Close a scene tab",
    "mixar_projects": "List recent projects",
    "mixar_project_open": "Open a recent project",
}
DESCRIPTIONS = {
    "mixar_ui_context": "Read UI readiness and current/bound scene. Explicitly select an instance or bind its current session after changing documents. Can release your input ownership.",
    "mixar_ui_observe": "Inspect visible Mixar controls and regions. Returns fresh opaque context/target handles; optionally a screenshot. Inspect before each action.",
    "mixar_ui_act": "Drive one observed Mixar control or region through native events. Actions can overwrite values or activate destructive commands. User input cancels control. Gesture points are normalized bottom-left region coordinates. Never blindly retry an uncertain action.",
    "mixar_ui_wait": "Wait for matching visible controls to appear/disappear, with a bounded deadline. No Python expressions.",
    "mixar_ui_call_status": "Recover a local UI action's durable receipt without executing it again.",
    "mixar_scenes": "List the open Mixar scene tabs: name, session id, state and which one is shown. Free.",
    "mixar_scene_new": "Create a new Mixar scene tab exactly like the app's + New scene (camera, light, the current tab's render/unit/colour settings), show it, and pin this connection to it so later scene and UI tools target it. Use this instead of bpy.data.scenes.new in a script. At the 32-tab limit it refuses with scene_limit; do not retry, switch to a listed tab. Free.",
    "mixar_scene_switch": "Pin this connection to an existing scene tab by its session id from mixar_scenes and show it in the app. Free.",
    "mixar_scene_close": "Close a scene tab by its session id from mixar_scenes, like the scene tab rail: its chat is archived to History, and if this connection was pinned to it, it is pinned to the tab now shown. Refused for the last tab and while an agent (Mixie or another AI app) works in it. If the tab holds objects beyond its starting camera and light it is refused unless contents is 'discard': ask the user first, unless everything in it is work you made in this conversation. Use it to free a slot when mixar_scene_new reports scene_limit. Free.",
    "mixar_projects": "List the user's recent Mixar project files (name, folder, last modified, which is open) and whether the open file has unsaved changes. Use when the user asks to continue earlier work. Free.",
    "mixar_project_open": "Open a recent project by its id from mixar_projects, replacing the open file, and pin this connection to its shown scene tab so later tools target it. Refused while the open file is still working (an agent task, a render or running generation jobs). If the open file has unsaved changes it is refused unless unsaved is 'save' or 'discard': ask the user which first, never choose for them. Free.",
}


def validate(name, args):
    import json
    from jsonschema import Draft202012Validator
    if name not in SCHEMAS:
        raise UIError("unknown_tool", "Unknown UI tool")
    try:
        json.dumps(args, allow_nan=False)
    except (ValueError, TypeError):
        raise UIError("invalid_arguments", "UI arguments must be finite JSON values") from None
    if next(Draft202012Validator(SCHEMAS[name]).iter_errors(args), None):
        raise UIError("invalid_arguments", "Arguments do not match the UI tool schema")


def tools():
    return [{"name": name, "title": TITLES[name], "description": DESCRIPTIONS[name], "inputSchema": schema,
             "annotations": {"title": TITLES[name], "readOnlyHint": name in READ_ONLY,
                             "destructiveHint": name in DESTRUCTIVE,
                             "openWorldHint": name == "mixar_ui_act"},
             "_meta": {"mixar/billing": {"invocation_credits": 0, "surface": "local_ui"},
                       "mixar/domain": DOMAINS[name]}}
            for name, schema in SCHEMAS.items()]
