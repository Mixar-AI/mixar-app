# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Export the live Mixar scene for Unreal (USD / FBX / GLB)."""

from __future__ import annotations

import ntpath
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

import bpy

from mixar.modules.asset_search.utils.preview_render import safe_temp_filename
from mixar.modules.common.i18n import n_

from .constants import UNREAL_FBX_AXIS_FORWARD, UNREAL_FBX_AXIS_UP

_EXTENSIONS = {"usd": ".usd", "fbx": ".fbx", "glb": ".glb"}
_MAX_NAME_CHARS = 50


def _select_export_objects(object_names: list[str] | None) -> list:
    view_layer = bpy.context.view_layer
    if bpy.ops.object.select_all.poll():
        bpy.ops.object.select_all(action="DESELECT")
    objects = []
    if object_names:
        for name in object_names:
            obj = bpy.data.objects.get(name)
            if obj is not None:
                objects.append(obj)
    else:
        objects = [
            obj
            for obj in bpy.context.scene.objects
            if obj.type in {"MESH", "ARMATURE", "EMPTY", "LIGHT", "CAMERA"}
            and obj.visible_get()
        ]
    meshes = [obj for obj in objects if obj.type == "MESH"]
    if not meshes:
        raise RuntimeError(n_("No mesh objects are available to export"))
    for obj in objects:
        try:
            obj.select_set(True)
        except RuntimeError:
            pass
    view_layer.objects.active = meshes[0]
    return meshes


def _run_operator(fmt: str, filepath: str) -> set:
    if fmt == "fbx":
        return bpy.ops.export_scene.fbx(
            filepath=filepath,
            use_selection=True,
            object_types={"MESH", "ARMATURE", "EMPTY", "CAMERA", "LIGHT"},
            axis_forward=UNREAL_FBX_AXIS_FORWARD,
            axis_up=UNREAL_FBX_AXIS_UP,
            apply_unit_scale=True,
            use_mesh_modifiers=True,
            bake_anim=True,
            add_leaf_bones=False,
            use_armature_deform_only=True,
            path_mode="COPY",
            embed_textures=True,
            bake_anim_use_all_bones=True,
        )
    if fmt == "glb":
        return bpy.ops.export_scene.gltf(
            filepath=filepath,
            export_format="GLB",
            use_selection=True,
            # glTF walks every scene without this; a selected object in
            # another scene would otherwise ride along as a second scene.
            use_active_scene=True,
            export_texcoords=True,
            export_normals=True,
            export_materials="EXPORT",
            export_cameras=True,
            export_lights=True,
            export_apply=True,
        )
    if fmt == "usd":
        return bpy.ops.wm.usd_export(
            filepath=filepath,
            selected_objects_only=True,
            export_materials=True,
            export_uvmaps=True,
            export_normals=True,
            export_animation=True,
            export_armatures=True,
            export_cameras=True,
            export_lights=True,
        )
    raise ValueError(f"Unsupported format: {fmt}")


def _reserve_export_path(directory: str, name: str, extension: str) -> Path:
    """Reserve the sanitized filename across windows exporting in the same second."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem = safe_temp_filename(name or "mixar_scene")[:_MAX_NAME_CHARS]
    # CON.001 remains a device name even after appending a timestamp and suffix.
    filename = f"{stem}_{stamp}{extension}"
    reserved = (ntpath.isreserved(filename) if hasattr(ntpath, "isreserved")
                else PureWindowsPath(filename).is_reserved())
    if reserved:
        stem = "_" + stem
    path = Path(directory) / f"{stem}_{stamp}{extension}"
    try:
        path.touch(exist_ok=False)
    except FileExistsError:
        path = Path(directory) / f"{stem}_{stamp}_{uuid.uuid4().hex[:12]}{extension}"
        path.touch(exist_ok=False)
    return path


def export_scene_for_unreal(fmt: str = "usd", object_names: list[str] | None = None, directory: str | None = None) -> dict:
    """Export the current Mixar scene with Unreal-friendly axes and materials."""
    fmt = fmt.lower()
    extension = _EXTENSIONS.get(fmt)
    if extension is None:
        raise ValueError(f"Unsupported format: {fmt}")

    directory = directory or os.path.join(tempfile.gettempdir(), "mixar-connector")
    os.makedirs(directory, exist_ok=True)

    active = bpy.context.view_layer.objects.active
    selected = list(bpy.context.selected_objects)
    mode = active.mode if active else "OBJECT"
    try:
        if active and mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        meshes = _select_export_objects(object_names)
        path = _reserve_export_path(directory, bpy.context.scene.name, extension)
        try:
            result = _run_operator(fmt, str(path))
            size = path.stat().st_size
            if "FINISHED" not in result or not size:
                raise RuntimeError(f"Mixar exporter returned {sorted(result)}")
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return {
            "ok": True,
            "format": fmt,
            "filepath": str(path),
            "filename": path.name,
            "mesh_count": len(meshes),
            "bytes": size,
        }
    finally:
        try:
            if bpy.ops.object.select_all.poll():
                bpy.ops.object.select_all(action="DESELECT")
            for obj in selected:
                if obj.name in bpy.context.view_layer.objects:
                    obj.select_set(True)
            if active is None:
                bpy.context.view_layer.objects.active = None
            elif active.name in bpy.context.view_layer.objects:
                bpy.context.view_layer.objects.active = active
                if mode != "OBJECT":
                    bpy.ops.object.mode_set(mode=mode)
        except Exception:
            pass
