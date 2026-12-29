# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Where a chat's games are built: web (the default), Godot or Unreal.

One choice per scene tab, kept on the Scene, shown by the composer's engine
chip and sent with every chat turn. The user picks it from the chip's card;
the agent sets it (``set_game_target``) before working on another engine, so
the chip always names what is being built. Main thread only: it writes the
Scene and may redraw.
"""

from __future__ import annotations

import bpy

from . import engine_connect

PROP = "mixie_chat_game_target"
TARGETS = ("web", "godot", "unreal")
LABELS = {"web": "Web", "godot": "Godot", "unreal": "Unreal"}
CAPABILITY = "game_target_v1"


def _scene(scene=None):
    return scene if scene is not None else getattr(bpy.context, "scene", None)


def get(scene=None) -> str:
    value = getattr(_scene(scene), PROP, "web")
    return value if value in TARGETS else "web"


def editor_for(target: str, st: dict) -> dict | None:
    """The live editor this target drives: the picked one if it is that
    engine, else the first of that engine. Web has none."""
    mine = [e for e in st.get("editors") or [] if e.get("engine") == target]
    return next((e for e in mine if e.get("id") == st.get("selected")), mine[0] if mine else None)


def _redraw() -> None:
    from . import engine_mirror
    from ..ui.properties import engine_chip_props

    if engine_mirror.apply_to_wm(bpy.context.window_manager):
        engine_chip_props._tag_island()


def set_target(target: str, scene=None) -> dict:
    """Point this chat at ``target``; its editor becomes the one driven."""
    target = str(target or "").strip().lower()
    scene = _scene(scene)
    if target not in TARGETS or scene is None:
        return {"success": False, "error": f"Unknown game target {target!r}."}
    setattr(scene, PROP, target)
    editor = editor_for(target, engine_connect.state())
    if editor:
        engine_connect.select(editor["id"])
    _redraw()
    return {"success": True, "target": target, "connected": target == "web" or editor is not None,
            "project_name": (editor or {}).get("project_name")}


def label(st: dict, scene=None) -> str:
    """The chip's text."""
    target = get(scene)
    if target == "web":
        return LABELS[target]
    editor = editor_for(target, st)
    if not editor:
        return LABELS[target]
    return f"{LABELS[target]} · {editor.get('project_name') or 'project'}"


def context(scene=None) -> dict | None:
    """What a turn tells the agent (names only). The engine fields describe the
    target's editor; with Web chosen they describe the linked one, if any, so
    a request naming that engine finds it."""
    st = engine_connect.state()
    target = get(scene)
    editor = editor_for(target, st)
    if target == "web":
        editor = next((e for e in st.get("editors") or [] if e.get("id") == st.get("selected")), None)
        if not editor:
            return None  # nothing to say: the default, and nothing linked
    elif editor and editor.get("id") != st.get("selected"):
        engine_connect.select(editor["id"])  # another tab picked since: drive this one
    out = {"target": target}
    if editor:
        out.update({"engine": editor.get("engine"), "version": editor.get("version"),
                    "project_name": editor.get("project_name"),
                    "adapter_version": editor.get("adapter_version")})
    return out
