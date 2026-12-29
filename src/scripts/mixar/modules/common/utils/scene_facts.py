# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""How heavy the open document is, as numbers and enums: never a name or a path.

The file's size is read once, right after it was loaded or saved (``note_file``), so the
snapshots taken every 30 s touch no disk: the project may be on a slow network drive.
Main thread only.
"""

from __future__ import annotations

import os

import bpy

FILE_KINDS = {".mixar": "mixar", ".blend": "blend"}
# Most demanding first: a window with one Rendered viewport is doing Rendered work.
_SHADING = ("RENDERED", "MATERIAL", "SOLID", "WIREFRAME")
MAX_MESHES = 50_000              # past this the polygon count costs more than it tells

_file: dict = {}


def note_file(path: str) -> None:
    """The document now lives at ``path`` ("" for an unsaved one)."""
    from mixar.modules.common.analytics.stability_events import size_band

    _file.clear()
    if not path:
        return
    try:
        size_mb = round(os.path.getsize(path) / (1024 * 1024))
    except OSError:
        return
    _file.update(file_size_mb=size_mb, file_size_band=size_band(size_mb),
                 file_kind=FILE_KINDS.get(os.path.splitext(path)[1].lower(), "other"))


def heaviest_shading(window_manager) -> str | None:
    found = {space.shading.type
             for window in window_manager.windows for area in window.screen.areas if area.type == "VIEW_3D"
             for space in (area.spaces.active,)}
    return next((kind for kind in _SHADING if kind in found), None)


def live_facts(context) -> dict:
    """What the 30 s snapshot needs: a few counts, no per-object work."""
    facts = {key: _file[key] for key in ("file_size_mb", "file_size_band") if key in _file}
    try:
        facts["object_count"] = len(bpy.data.objects)
        facts["viewport"] = heaviest_shading(context.window_manager)
    except Exception:  # noqa: BLE001 - optional context
        pass
    return facts


def document_facts() -> dict:
    """Once per file load: also polygons and datablock counts."""
    facts = dict(_file)
    try:
        data = bpy.data
        facts.update(
            object_count=len(data.objects), mesh_count=len(data.meshes), image_count=len(data.images),
            material_count=len(data.materials), library_count=len(data.libraries),
            scene_count=len(data.scenes), file_version=".".join(str(part) for part in data.version))
        if facts["mesh_count"] <= MAX_MESHES:
            facts["polygons_k"] = round(sum(len(mesh.polygons) for mesh in data.meshes) / 1000)
    except Exception:  # noqa: BLE001 - optional context
        pass
    return facts
