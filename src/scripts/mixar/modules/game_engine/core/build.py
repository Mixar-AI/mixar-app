# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The open scene as a playable folder.

``build`` validates, exports ``scene.glb``, derives ``game.json`` and fills a
fresh folder; only a folder that passed every check becomes the scene's
current build, so a failed build leaves the last good one playable.

Main thread: the export must be, and the rest (copying a few megabytes of
runtime, hashing the GLB) is instant beside it. Internal to the module: a
``BuildInfo`` carries a local path and is never given to the agent.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from mixar.config.logging_config import get_logger

from ..constants import SCENE_FILE
from . import bundle, game_glb, play_ready, scene_records, workspace
from .game_scripts import file_name
from .manifest import build_manifest
from .params import GameError, failure, scrub
from .players import has_no_player
from .validation import validate

_logger = get_logger(__name__)


@dataclass
class BuildInfo:
    build_id: str
    folder: str
    files: list  # [(name, bytes, sha256)]
    title: str
    created: float
    mark: str = ""  # the scene and runtime it was made from
    entities: int = 0
    stats: dict = field(default_factory=dict)

    def stale(self, scene) -> bool:
        """The scene (or the app's runtime) changed since. Cheap."""
        try:
            return self.mark != _mark(scene)
        except GameError:
            return False  # no runtime to build with: what there is, is the best there is


# The scene's session id -> its last good build. A scene keeps the id through a
# rename and never shares it, so a build cannot be taken for another scene's.
_current: dict = {}


def _mark(scene, runtime: dict | None = None) -> str:
    runtime = runtime or bundle.load_runtime(bundle.runtime_directory())
    return scene_records.fingerprint(scene) + runtime["mark"]


def mark(scene) -> str:
    """Another value once the scene's game would come out different. Cheap;
    "" when there is no runtime to build with."""
    try:
        return _mark(scene)
    except GameError:
        return ""


def _scene(scene):
    if scene is not None:
        return scene
    import bpy

    return bpy.context.scene


def _key(scene):
    return getattr(scene, "session_uid", None) or scene.name


def current(scene=None) -> BuildInfo | None:
    """The scene's last good build, while its folder is still there."""
    info = _current.get(_key(_scene(scene)))
    if info is not None and not os.path.isfile(os.path.join(info.folder, bundle.INDEX_FILE)):
        return None
    return info


def ensure(scene=None) -> tuple:
    """``(BuildInfo | None, result)``: the current build, made again if stale."""
    scene = _scene(scene)
    info = current(scene)
    if info is not None and not info.stale(scene):
        return info, {"ok": True}
    result = build(scene)
    return (current(scene), result) if result.get("ok") else (None, result)


def build(scene=None) -> dict:
    """Build the scene; ``{ok, build_id, files, bytes, entities, warnings}`` or
    ``{ok: False, error, errors, warnings}``. Never raises, names no path."""
    warnings: list = []
    try:
        result = _build(_scene(scene), warnings)
    except GameError as exc:
        result = failure(str(exc), warnings=warnings)
    except Exception as exc:  # noqa: BLE001 - the agent always gets a dict
        _logger.warning("game build failed: %s", exc)
        result = failure(f"The build failed ({type(exc).__name__}): {scrub(exc)}", warnings=warnings)
    play_ready.built(scene, result)
    return result


def _build(scene, warnings: list) -> dict:
    from . import mesh_access

    runtime_dir = bundle.runtime_directory()
    runtime = bundle.load_runtime(runtime_dir)  # before a long export, not after it
    mesh_access.object_mode()
    mesh_access.refresh()
    snapshot = scene_records.measure(scene, scene_records.read(scene))
    problems = validate(snapshot)
    warnings += problems["warnings"]
    if problems["errors"]:
        return _refused(problems["errors"], warnings)
    meshes = scene_records.visible_meshes(scene)
    warnings += game_glb.material_warnings(meshes)
    build_id, staging = workspace.make_staging()
    try:
        glb = {"nodes": set(), "clips": [], "stats": {}}
        if meshes:
            path = os.path.join(staging, SCENE_FILE)
            warnings += game_glb.export(path, meshes, scene)
            glb = game_glb.inspect(path)
        manifest, errors, more = build_manifest(
            snapshot["document"], snapshot["records"], glb["nodes"], scene_name=snapshot["scene_name"],
            parents=snapshot["parents"], engine=runtime["engine"], has_scene=bool(meshes))
        warnings += more + missing_clips(manifest, glb["clips"])
        if errors:
            workspace.discard(staging)
            return _refused(errors, warnings)
        scripts = shipped_scripts(manifest, snapshot["document"]["scripts"])
        files = bundle.assemble(staging, runtime_dir, runtime, manifest, scripts)
        # The export swaps materials and selection and puts them back, so the
        # mark is taken after it, from the scene as it was left.
        mark = _mark(scene, runtime)
        folder = workspace.commit(build_id, staging)
    except BaseException:
        workspace.discard(staging)
        raise
    info = BuildInfo(build_id, folder, files, manifest["title"], time.time(), mark,
                     len(manifest["entities"]), glb["stats"])
    _current[_key(scene)] = info
    workspace.prune_later({one.build_id for one in _current.values()})
    return {
        "ok": True, "build_id": build_id, "title": info.title,
        "player": False if has_no_player(snapshot["document"]) else manifest["player"],
        "files": len(files), "bytes": sum(size for _name, size, _sha in files),
        "entities": info.entities, "scene": glb["stats"], "scripts": sorted(scripts),
        "warnings": list(dict.fromkeys(warnings)),
    }


def _refused(errors: list, warnings: list) -> dict:
    more = f" (and {len(errors) - 1} more, see errors)" if len(errors) > 1 else ""
    return failure(f"The game was not built: {errors[0]}{more}", errors=errors,
                   warnings=list(dict.fromkeys(warnings)))


def shipped_scripts(manifest: dict, scripts: dict) -> dict:
    """The scripts the manifest loads. One nothing uses stays home."""
    used = set(manifest["scripts"])
    for entity in manifest["entities"]:
        used.update(entry.get("src") for entry in (entity["components"].get("script") or {}).get("files") or [])
    return {name: source for name, source in scripts.items() if file_name(name) in used}


def missing_clips(manifest: dict, clips: list) -> list:
    """Animation names no clip in the exported scene has."""
    out = []
    for entity in manifest["entities"]:
        components = entity["components"]
        named = [(components.get("animation") or {}).get("clip"),
                 *((components.get("character") or {}).get("animations") or {}).values()]
        for name in dict.fromkeys(n for n in named if isinstance(n, str) and n and n not in clips):
            known = f" It has: {', '.join(clips[:8])}." if clips else " It has no animations."
            out.append(f"{entity['id']} plays the clip '{name}', which the exported scene does not have.{known}")
    return out
