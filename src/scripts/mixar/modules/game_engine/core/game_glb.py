# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The scene as ``scene.glb``, through the shared export lane and no other
way (main thread). Same preparation as Publish to Web, own preset profile."""

from __future__ import annotations

from ..constants import EXPORT_PROFILE, EXPORT_TOOL, EXPORT_VIA
from .params import GameError, scrub


def material_warnings(meshes) -> list:
    """Materials whose nodes the glTF exporter cannot carry over.

    Publish to Web bakes those in a background process; a build is synchronous,
    so it says which ones will look plain instead."""
    try:
        from mixar.modules.web_publish.core.shader_textures import material_plan
    except ImportError:
        return []
    names = {}
    for obj in meshes:
        for material in obj.data.materials:
            if material is None or material.name in names:
                continue
            try:
                plan = material_plan(material)
                names[material.name] = bool(plan)
            except RuntimeError:  # its nodes cannot even be baked as they are
                names[material.name] = True
            except Exception:  # noqa: BLE001 - advice must never stop a build
                names[material.name] = False
    plain = [name for name, needs_bake in names.items() if needs_bake]
    if not plain:
        return []
    return [f"These materials use procedural nodes that a game cannot show, so they will look plain: "
            f"{', '.join(plain[:8])}. Bake them to image textures, or give them a plain colour."]


def export(filepath: str, meshes, scene) -> list:
    """Write the GLB; returns warnings. Raises GameError."""
    from mixar.modules.web_publish.core.glb_export import ExportError, export_glb

    try:
        result = export_glb(filepath, meshes, scene=scene, profile=EXPORT_PROFILE, via=EXPORT_VIA,
                            tool=EXPORT_TOOL, destination="game_engine")
    except ExportError as exc:
        raise GameError(f"The scene could not be exported: {scrub(exc)}") from None
    except RuntimeError as exc:  # the paint preparation's refusals name the material
        raise GameError(f"The scene could not be prepared for export: {scrub(exc)}") from None
    return _for_a_game(result.get("warning"))


#: What a game build says where the shared lane tells a three.js developer to
#: load the HDRI: the engine draws its own sky and sun.
WORLD_NOTE = ("The Blender World (sky or HDRI) is not exported: the game draws its own sky and sun. "
              "Set them with configure_game, under settings.render (sky, sky_color, sun, fog).")


def _for_a_game(warning) -> list:
    from mixar.modules.space_mixie_chat.core.export_web import WORLD_NOTE as shared

    text = str(warning or "").replace(shared, "").strip()
    return ([text] if text else []) + ([WORLD_NOTE] if warning and shared in str(warning) else [])


def inspect(filepath: str) -> dict:
    """``{nodes: set of names, clips: [...], stats}`` from the written file."""
    from mixar.modules.space_mixie_chat.core.export_verify import read_glb_json

    try:
        document = read_glb_json(filepath)
    except (OSError, ValueError) as exc:
        raise GameError(f"The exported scene could not be read back: {scrub(exc)}") from None
    nodes = [str(node.get("name") or "") for node in document.get("nodes") or []]
    return {
        "nodes": {name for name in nodes if name},
        "clips": [str(clip.get("name") or "") for clip in document.get("animations") or []],
        "stats": {"nodes": len(nodes), "meshes": len(document.get("meshes") or []),
                  "materials": len(document.get("materials") or []),
                  "textures": len(document.get("images") or []),
                  "animations": len(document.get("animations") or [])},
    }
