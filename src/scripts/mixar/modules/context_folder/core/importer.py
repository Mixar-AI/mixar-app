# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bring a folder file into the scene: models as objects, images as images,
and from a scene file (.mixar / .blend) only the datablocks the agent names.

Called on the MAIN thread by the backend's ``import_folder_file`` script
template, so it runs through the agent script lane (scene routing, undo
checkpoints, the render gate). The result names objects / images and the
file's folder-relative path — never the absolute one.

A scene file is never appended whole: every mesh, material and packed image
would stay in the user's file. The agent reads it in a worker first
(``core/reference.py``) and names what it wants here; Blender appends those
datablocks and the ones they use (a material's images and node groups).
"""

import os

from ..constants import (
    KIND_IMAGE,
    KIND_MODEL,
    KIND_SCENE,
    MAX_IMPORT_NAMES,
    MAX_SCENE_IMPORT_NAMES,
    SCENE_IMPORT_TYPES,
)
from . import grants
from .errors import ContextFolderError, public_error
from .file_set import local_roots
from .paths import existing_file, file_kind, normalize_relative_path
from .registry import get_registry

# The picker lane's importers plus the formats a reference folder commonly
# holds (scene files are KIND_SCENE, appended by name below).
_EXTRA_IMPORTERS = {
    ".stl": ("wm", "stl_import"),
    ".ply": ("wm", "ply_import"),
    ".abc": ("wm", "alembic_import"),
}


def _importers() -> dict:
    from mixar.modules.space_mixie_chat.core.agent_import import _IMPORTERS

    return {**_IMPORTERS, **_EXTRA_IMPORTERS}


# What an import from a scene file reports as added (counted, not listed).
_COUNTED_TYPES = ("objects", "collections", "meshes", "curves", "materials", "node_groups",
                  "images", "worlds", "cameras", "lights", "actions", "textures")


def _wanted_names(names) -> dict:
    """``{type: [name, ...]}`` from ``[{"type", "name"}]``, or a refusal."""
    if not isinstance(names, (list, tuple)) or not names:
        raise ContextFolderError("names_required", "Name the datablocks to import from that scene file "
                                 "(look inside it with inspect_folder_scene first)")
    if len(names) > MAX_SCENE_IMPORT_NAMES:
        raise ContextFolderError("invalid_names", f"Import at most {MAX_SCENE_IMPORT_NAMES} datablocks at once")
    wanted = {}
    for entry in names:
        kind = entry.get("type") if isinstance(entry, dict) else None
        name = entry.get("name") if isinstance(entry, dict) else None
        if kind not in SCENE_IMPORT_TYPES or not isinstance(name, str) or not name:
            raise ContextFolderError("invalid_names", "Each name is {type, name} with type one of: "
                                     + ", ".join(SCENE_IMPORT_TYPES))
        if name not in wanted.setdefault(kind, []):
            wanted[kind].append(name)
    return wanted


def _drop_new_libraries(bpy, known: set) -> None:
    """An append leaves a Library entry naming the source file's absolute path
    in the session (Outliner, agent scripts) even though nothing stays linked.
    Remove the entries this append created that no datablock links from;
    ``libraries.remove`` would also delete linked data, hence the check."""
    for library in [lib for lib in bpy.data.libraries if lib.as_pointer() not in known]:
        if not any(getattr(block, "library", None) == library for block in bpy.data.user_map()):
            bpy.data.libraries.remove(library)


def _append_names(bpy, filepath: str, relative: str, names) -> dict:
    """Append only the named datablocks of a scene file (and what they use).
    Objects and collections go into one new collection named after the file
    in the current scene; materials, node groups, images and worlds are only
    added to the file's data, under the names Blender gave them, with a fake
    user while nothing uses them so a save keeps them."""
    wanted = _wanted_names(names)
    before = {kind: len(getattr(bpy.data, kind)) for kind in _COUNTED_TYPES}
    known_libraries = {library.as_pointer() for library in bpy.data.libraries}
    missing = []
    with bpy.data.libraries.load(filepath, link=False) as (source, target):
        for kind, wanted_names in wanted.items():
            available = set(getattr(source, kind))
            missing += [f"{kind} {name!r}" for name in wanted_names if name not in available]
        if not missing:
            for kind, wanted_names in wanted.items():
                setattr(target, kind, list(wanted_names))
    _drop_new_libraries(bpy, known_libraries)
    if missing:
        raise ContextFolderError("names_not_found", ("Not in that file: " + ", ".join(missing))[:300])
    loaded ={kind: [block for block in getattr(target, kind) if block is not None] for kind in wanted}
    result = {"success": True, "imported": {kind: [block.name for block in blocks]
                                            for kind, blocks in loaded.items()}}
    for kind in ("materials", "node_groups", "images", "worlds"):
        for block in loaded.get(kind, ()):
            if not block.users:
                block.use_fake_user = True  # nothing uses it yet: keep it through a save
    objects, collections = loaded.get("objects", []), loaded.get("collections", [])
    if objects or collections:
        collection = bpy.data.collections.new(os.path.splitext(os.path.basename(relative))[0])
        bpy.context.scene.collection.children.link(collection)
        for obj in objects:
            collection.objects.link(obj)
        for child in collections:
            collection.children.link(child)
        roots = sorted(obj.name for obj in objects if obj.parent is None)
        if roots:
            result["imported_object_names"] = roots[:MAX_IMPORT_NAMES]
        result["collection"] = collection.name
    added = {kind: len(getattr(bpy.data, kind)) - count for kind, count in before.items()}
    result["added"] = {kind: count for kind, count in added.items() if count}
    return result


def _load_image(bpy, filepath: str, relative: str, to_moodboard: bool) -> dict:
    image = bpy.data.images.load(filepath, check_existing=True)
    result = {"success": True, "image_name": image.name,
              "width": int(image.size[0]), "height": int(image.size[1])}
    if to_moodboard:
        from mixar.modules.space_mixie_chat.core.attachment_board_sync import (
            mirror_attachment_to_moodboard,
        )

        mirror_attachment_to_moodboard(bpy.context.scene, image.name, "BLEND_DATA")
        on_board = {getattr(getattr(item, "image", None), "name", "")
                    for item in getattr(bpy.context.scene, "mixie_moodboard_images", ())}
        result["on_moodboard"] = image.name in on_board
    return result


def import_folder_file(session_id: str, folder_id: str, path: str, to_moodboard: bool = False,
                       names=None) -> dict:
    """Import one file of an attached folder into the current scene. A scene
    file needs ``names`` (``[{"type", "name"}]``); other kinds ignore it."""
    import bpy

    root = None
    try:
        if not grants.is_granted(session_id, folder_id):
            raise ContextFolderError("folder_not_attached",
                                     "That folder is not attached to this chat")
        root = get_registry().resolve(folder_id)
        relative = normalize_relative_path(path)
        filepath = str(existing_file(root, relative))
        kind = file_kind(relative)
        if kind == KIND_IMAGE:
            result = _load_image(bpy, filepath, relative, bool(to_moodboard))
        elif kind == KIND_SCENE:
            result = _append_names(bpy, filepath, relative, names)
        elif kind != KIND_MODEL:
            raise ContextFolderError("not_importable", "Only 3D models, images and named datablocks "
                                     "of scene files can be imported")
        else:
            from mixar.modules.space_mixie_chat.core.agent_import import import_model_path

            importers = _importers()
            if os.path.splitext(relative)[1].lower() not in importers:
                raise ContextFolderError("not_importable", "No importer is available for that format")
            result = import_model_path(filepath, importers)
            result.pop("file_basename", None)
    except Exception as exc:  # noqa: BLE001 — every failure becomes a path-free reply
        return public_error(exc)
    if not result.get("success"):
        # Importer messages can quote the file; keep only the relative form.
        message = str(result.get("error") or "The import failed")
        for local in local_roots(root):
            for form in {local, local.replace("/", "\\")}:
                message = message.replace(form, "")
        return {"success": False, "error": {"code": "import_failed", "message": message[:300]}}
    result["path"] = relative
    return result
