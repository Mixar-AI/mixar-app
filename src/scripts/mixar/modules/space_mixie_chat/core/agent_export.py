# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Non-destructive Blender-native export execution for the agent's
``export_scene`` tool (export contract §1).

The backend never sees a path: the user picks the destination in
``mixie_chat.choose_export_location`` (a ``file_save`` question), which
parks it in ``export_destination`` under the session id; ``run_export``
pops it, exports the resolved meshes (plus the armatures they need) with
the native exporter under the ``use_case`` preset (``export_presets``) and
the ``animations`` clip selection (``export_clips``), verifies the written
file (``export_verify``) and reports a basename only. ``run_export_to`` is
the picker-less path into a folder KIND (downloads / library / temp);
``export_to_path`` is the same pipeline for a caller that owns its
destination (Publish to Web).

``inspect_export`` runs the readiness preflight (``export_preflight``) so
the agent can offer "Fix and Export" (``repair_export``) before the picker.
"""

from __future__ import annotations

import os
import re
import stat
import time
from contextlib import nullcontext

import bpy

from .export_verification_status import verification_status, verification_warning

from .export_clips import animation_kwargs, clip_selection
from .export_destination import pop_destination
from .export_extras_filter import strip_private_extras
from .export_materials import temporary_export_materials as _temporary_export_materials
from .export_obj_textures import staged_obj_textures
from .export_preflight import (
    active_mixar_nodes,  # noqa: F401 — kept importable from here
    clear_repair_cache,
    export_targets,
    material_images,
    preflight_meshes,
    repair_export,  # noqa: F401 — re-exported for the backend's repair call
    run_preflight,
)
from .export_presets import PRESETS, preset_kwargs, preset_report, stl_kwargs  # noqa: F401
from .export_verify import file_clip_names, verify_export, writes_gltf_skin
from .export_web import is_web_gltf, web_scene_objects

EXTENSIONS = {"fbx": ".fbx", "glb": ".glb", "gltf": ".gltf", "obj": ".obj",
              "usd": ".usd", "usdc": ".usdc", "usdz": ".usdz", "stl": ".stl"}
# Static formats: no rig or animation reaches the file.
STATIC_WARNINGS = {
    "obj": "OBJ is static-only; rigs and animation were omitted.",
    "stl": "STL is geometry-only; materials, textures, rigs and animation were omitted.",
}
FOLDER_KINDS = ("downloads", "library", "temp")
MESH_NAME_LIMIT = 24


def _required_armatures(meshes) -> set:
    armatures = set()
    for mesh in meshes:
        if mesh.parent and mesh.parent.type == 'ARMATURE':
            armatures.add(mesh.parent)
        for modifier in mesh.modifiers:
            if modifier.type == 'ARMATURE' and modifier.object:
                armatures.add(modifier.object)
    return armatures


def _exporter(fmt: str):
    if fmt == "fbx":
        return bpy.ops.export_scene.fbx
    if fmt in ("glb", "gltf"):
        return bpy.ops.export_scene.gltf
    if fmt == "obj":
        return bpy.ops.wm.obj_export
    if fmt in ("usd", "usdc", "usdz"):
        return bpy.ops.wm.usd_export
    if fmt == "stl":
        return bpy.ops.wm.stl_export
    raise ValueError(f"Unsupported export format: {fmt}")


def _run_operator(fmt: str, filepath: str, use_case: str, animations,
                  overrides: dict | None = None, profile: str = "") -> tuple[set, dict, str, str]:
    """Run the native exporter under the preset; returns
    ``(status, kwargs, animation_mode, warning)``."""
    kwargs = preset_kwargs(use_case, fmt, profile)
    anim, mode, warning = animation_kwargs(fmt, animations)
    kwargs.update(anim)
    kwargs.update(overrides or {})
    if fmt in ("glb", "gltf"):
        kwargs["export_format"] = 'GLB' if fmt == "glb" else 'GLTF_SEPARATE'
    status = _exporter(fmt)(filepath=filepath, **kwargs)
    return status, kwargs, mode, warning


def _destination_stat(filepath: str) -> os.stat_result | None:
    try:
        return os.stat(filepath)
    except FileNotFoundError:
        return None


def _file_revision(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _require_written_file(filepath: str, before: os.stat_result | None) -> int:
    after = _destination_stat(filepath)
    if after is None or not stat.S_ISREG(after.st_mode) or after.st_size <= 0:
        raise RuntimeError("The exporter did not create a non-empty file")
    if before is not None and _file_revision(after) == _file_revision(before):
        raise RuntimeError("The exporter left the previous file unchanged")
    return after.st_size


def scrub_error(exc: BaseException) -> str:
    """Blender's exporters echo absolute paths; drop every path-like word."""
    words = str(exc).replace("\n", " ").split(" ")
    clean = " ".join(w for w in words if "/" not in w and "\\" not in w)
    return clean.strip()[:200] or exc.__class__.__name__


def _images_expected(meshes) -> int:
    images = set()
    for mesh in meshes:
        for material in getattr(mesh.data, "materials", ()) or ():
            for image in material_images(material):
                images.add(id(image))
    return len(images)


def _telemetry(context, fmt, spec, *, success, extension="", extra=None, started=None,
               via="agent", tool="export_scene"):
    try:
        from mixar.modules.common.analytics.export_events import capture_export
        properties = {
            "via": via, "tool": tool,
            "scope": str(spec.get("target_scope") or "scene"),
            "use_case": str(spec.get("use_case") or "other"),
            "destination_kind": str(spec.get("destination") or "ask"),
        }
        if started is not None:
            properties["duration_ms"] = int((time.perf_counter() - started) * 1000)
        properties.update(extra or {})
        capture_export(context, export_format=fmt, success=success,
                       extension=extension, extra=properties)
    except Exception:
        pass


def _telemetry_initiated(context, fmt, via="agent", tool="export_scene"):
    try:
        from mixar.modules.common.analytics.export_events import capture_export_initiated
        capture_export_initiated(context, fmt, via=via, tool=tool)
    except Exception:
        pass


def _native_save_required(spec: dict) -> dict | None:
    if str(spec.get("format") or "").lower().lstrip(".") in {"blend", "mixar"}:
        return {
            "success": False,
            "delivery_status": "native_save_required",
            "error": "Use File > Save As in Mixar to save an editable project.",
        }
    return None


def run_export(session_id: str, spec: dict) -> dict:
    """Consume the local destination and export while restoring UI state."""
    filepath = pop_destination(session_id)
    if result := _native_save_required(spec):
        clear_repair_cache(session_id)
        return result
    if not filepath:
        return {"success": False, "error": "No export destination was selected"}
    try:
        return export_to_path(filepath, spec)
    finally:
        clear_repair_cache(session_id)


def export_to_path(filepath: str, spec: dict, *, via: str = "agent",
                   tool: str = "export_scene") -> dict:
    """Export ``spec`` to ``filepath`` (whose extension must match the format)
    with the shared preset, clip, material-swap and verification pipeline.

    ``spec["profile"]`` names extra preset overrides (``export_presets.PROFILES``,
    e.g. ``web_publish``). Used by ``run_export`` and by callers that own
    their destination (``web_publish``); ``via``/``tool`` tag telemetry."""
    started = time.perf_counter()
    fmt = str(spec.get("format") or "").lower().lstrip(".")
    extension = EXTENSIONS.get(fmt)
    if result := _native_save_required(spec):
        return result
    if extension is None or os.path.splitext(filepath)[1].lower() != extension:
        return {"success": False, "error": "Export destination extension mismatch"}
    context = bpy.context
    _telemetry_initiated(context, fmt, via, tool)

    active = context.view_layer.objects.active
    selected = list(context.selected_objects)
    mode = active.mode if active else 'OBJECT'
    scene = context.scene
    animations = spec.get("animations", None)
    if animations is not None:
        animations = [str(name) for name in animations]
    counts = {}
    stage = "prepare"
    try:
        before = _destination_stat(filepath)
        if active and mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        # The meshes the preflight resolved (names carried in the spec or
        # remembered client-side), never the live selection: operators run
        # since may have changed it.
        stage = "resolve_targets"
        meshes = export_targets(spec)
        if not meshes:
            return {"success": False, "error": "No mesh objects match the export target"}
        stage = "prepare"
        try:
            readiness_bypassed = not preflight_meshes(spec, meshes).get("ready", True)
        except Exception:
            readiness_bypassed = False
        armatures = _required_armatures(meshes)
        counts = {"mesh_count": len(meshes), "armature_count": len(armatures),
                  "readiness_bypassed": readiness_bypassed}
        use_case = str(spec.get("use_case") or "other")
        # three.js: groups, cameras and lights ride along (export_web).
        staging, scene_objects, web_warning = (
            web_scene_objects(meshes, str(spec.get("target_scope") or "scene"), scene)
            if is_web_gltf(use_case, fmt) else (set(), None, ""))
        export_objects = set(meshes) | armatures | staging
        if bpy.ops.object.select_all.poll():
            bpy.ops.object.select_all(action='DESELECT')
        for obj in export_objects:
            obj.select_set(True)
        context.view_layer.objects.active = meshes[0]
        staged, textures_folder = 0, ""
        # STL is geometry only: no clip muting, material swap or texture
        # staging — the mesh is written as posed at the current frame.
        stl = fmt == "stl"
        clip_ctx = (nullcontext(([], [])) if stl
                    else clip_selection(armatures, animations, scene))
        with clip_ctx as (clips, clips_missing):
            with nullcontext() if stl else _temporary_export_materials(meshes):
                # OBJ: packed / generated images never reach the .mtl, so they
                # are staged beside the OBJ and referenced relatively.
                texture_ctx = (staged_obj_textures(meshes, filepath) if fmt == "obj"
                               else nullcontext((0, "")))
                with texture_ctx as (staged, textures_folder):
                    overrides = ({"path_mode": "RELATIVE"} if staged
                                 else stl_kwargs(spec) if stl else None)
                    stage = "exporter"
                    status, kwargs, anim_mode, warning = _run_operator(
                        fmt, filepath, use_case, animations, overrides,
                        str(spec.get("profile") or ""),
                    )
                    if 'FINISHED' not in status:
                        raise RuntimeError(f"Blender exporter returned {sorted(status)}")
                    stage = "restore_staging"
        stage = "confirm_write"
        size = _require_written_file(filepath, before)
        stage = "sanitize"
        # Privacy: custom-property extras would carry Mixar's registered
        # scene state (chat draft, transcript…). A failed strip fails the export.
        extras_stripped = (strip_private_extras(filepath, fmt)
                           if fmt in ("glb", "gltf") and kwargs.get("export_extras") else 0)
        if fmt in STATIC_WARNINGS:
            warning = STATIC_WARNINGS[fmt]
            clips = []
        warning = " ".join(w for w in (warning.strip(), web_warning) if w)
        if extras_stripped:
            size = _require_written_file(filepath, before)
        stage = "verify"
        verification = verify_export(filepath, fmt, {
            "mesh_count": len(meshes), "armature_count": len(armatures),
            "skinned_meshes": 0 if stl else sum(1 for m in meshes if writes_gltf_skin(m)),
            "clips": clips if animations is not None and not stl else None,
            # STL has no objects: every mesh lands in the file as one solid.
            "joined": stl,
            "images_expected": (staged if fmt == "obj" else 0 if stl
                                else _images_expected(meshes)),
            "compression": ("draco" if kwargs.get("export_draco_mesh_compression_enable")
                            else "none"),
            "stl_scale": kwargs.get("global_scale") if stl else None,
            "lights": scene_objects["lights"] if scene_objects else None,
            "cameras": scene_objects["cameras"] if scene_objects else None,
        })
        stage = "result"
        if verification.get("checked") and verification.get("animations"):
            # Names as the FILE holds them, mapped back to the scene clip names
            # (FBX re-imports them as "<armature>|<stack>|<clip>").
            file_clips = file_clip_names(clips, verification["animations"])
            clips = file_clips if animations is None else [c for c in file_clips if c in clips] or clips
        warning = " ".join(filter(None, (warning, verification_warning(verification))))
        result = {
            "success": True,
            "delivery_status": verification_status(verification),
            "filepath_basename": os.path.basename(filepath),
            "format": fmt,
            "mesh_count": len(meshes),
            "armature_count": len(armatures),
            "mesh_names": [obj.name for obj in meshes][:MESH_NAME_LIMIT],
            "file_size_bytes": size,
            "warning": warning.strip(),
            "clips": clips,
            "clips_requested": animations,
            "clips_missing": clips_missing,
            "preset": preset_report(use_case, fmt, kwargs, anim_mode),
            "textures_folder": textures_folder,
            "extras_stripped": extras_stripped,
            "verification": verification,
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }
        if scene_objects is not None:
            result["scene_objects"] = scene_objects
        _telemetry(context, fmt, spec, success=True, extension=extension, started=started,
                   via=via, tool=tool, extra={
            **counts, "clip_count": len(clips),
            "delivery_status": verification_status(verification),
            "verification_checked": bool(verification.get("checked")),
            "verification_passed": bool(verification.get("passed")),
            "issue_count": len(verification.get("issues") or []),
            "file_size_kb": int(size // 1024), "extras_stripped": extras_stripped,
        })
        return result
    except Exception as exc:
        _telemetry(context, fmt, spec, success=False, extension=extension, started=started,
                   via=via, tool=tool, extra={**counts, "verification_checked": False,
                          "verification_passed": False, "issue_count": 0,
                          # Exception text can contain local paths and asset names.
                          "failure_stage": stage, "error_type": type(exc).__name__,
                          "error_errno": exc.errno if isinstance(exc, OSError) else None})
        result = {"success": False,
                  "error": f"Export failed during {stage} ({type(exc).__name__}): {scrub_error(exc)}"}
        if stage == "confirm_write":
            result["delivery_status"] = "write_failed"
        return result
    finally:
        try:
            if bpy.ops.object.select_all.poll():
                bpy.ops.object.select_all(action='DESELECT')
            for obj in selected:
                if obj.name in context.view_layer.objects:
                    obj.select_set(True)
            if active and active.name in context.view_layer.objects:
                context.view_layer.objects.active = active
                if mode != 'OBJECT':
                    bpy.ops.object.mode_set(mode=mode)
        except Exception:
            pass


def resolve_export_folder(kind: str) -> str:
    """A client-side folder for a picker-less export. Only the KIND is ever
    reported back; the path stays on this machine."""
    kind = str(kind or "downloads").lower()
    if kind == "downloads":
        home = os.path.expanduser("~")
        for name in ("Downloads", "downloads"):
            folder = os.path.join(home, name)
            if os.path.isdir(folder):
                return folder
        return os.path.join(home, "Downloads")
    if kind == "library":
        for lib in bpy.context.preferences.filepaths.asset_libraries:
            if lib.path:
                return os.path.join(bpy.path.abspath(lib.path), "exports")
    return os.path.join(bpy.app.tempdir or os.path.expanduser("~"), "mixar_exports")


def _unique_path(folder: str, stem: str, extension: str) -> str:
    candidate = os.path.join(folder, stem + extension)
    index = 2
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{stem}_{index}{extension}")
        index += 1
    return candidate


def safe_stem(value, extension: str = "") -> str:
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", str(value or "export")).strip(" .")[:72] or "export"
    if extension and stem.lower().endswith(extension):
        stem = stem[: -len(extension)].strip(" .") or "export"
    return stem


def run_export_to(session_id: str, spec: dict, folder_kind: str = "downloads") -> dict:
    """Picker-less export: write ``<suggested_filename>.<ext>`` into the user's
    Downloads (or library / temp) folder, never overwriting, and report the
    basename plus the folder KIND."""
    if result := _native_save_required(spec):
        return result
    fmt = str(spec.get("format") or "").lower().lstrip(".")
    extension = EXTENSIONS.get(fmt)
    if extension is None:
        return {"success": False, "error": f"Unsupported export format: {fmt}"}
    kind = str(folder_kind or "downloads").lower()
    if kind not in FOLDER_KINDS:
        return {"success": False, "error": f"unknown export folder kind {kind!r}"}
    folder = resolve_export_folder(kind)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        return {"success": False, "error": f"could not create the {kind} folder ({exc.__class__.__name__})"}
    from .export_destination import set_destination
    set_destination(session_id, _unique_path(folder, safe_stem(spec.get("suggested_filename"), extension), extension))
    spec = {**spec, "destination": kind}
    result = run_export(session_id, spec)
    if result.get("success"):
        result["folder"] = kind
    return result


def run_export_to_remembered(session_id: str, request_id: str, spec: dict) -> dict:
    """Export into the folder the user picked earlier for ``request_id``
    (see ``export_destination.remember_export_folder``), never overwriting.
    Without such a folder returns ``{"success": False, "remembered": False}``
    with NO error text — the backend then opens the picker. Never a path."""
    if result := _native_save_required(spec):
        return {**result, "remembered": False}
    from .export_destination import has_destination, remembered_export_folder, set_destination
    if has_destination(session_id):
        # The picker just parked a path for THIS call (the tool re-runs after its
        # interrupt): that pick is consumed by run_export, never mistaken for an
        # earlier one — the answer must not say "previously chosen folder".
        return {"success": False, "remembered": False}
    folder = remembered_export_folder(session_id, request_id)
    if not folder or not os.path.isdir(folder):
        return {"success": False, "remembered": False}
    fmt = str(spec.get("format") or "").lower().lstrip(".")
    extension = EXTENSIONS.get(fmt)
    if extension is None:
        return {"success": False, "remembered": True, "error": f"Unsupported export format: {fmt}"}
    set_destination(session_id, _unique_path(folder, safe_stem(spec.get("suggested_filename"), extension), extension))
    result = run_export(session_id, {**spec, "destination": "ask"})
    result["remembered"] = True
    if result.get("success"):
        result["folder"] = "chosen earlier"
    return result


def inspect_export(spec: dict) -> dict:
    """RPC entrypoint used before the native save picker is opened."""
    if result := _native_save_required(spec):
        return {**result, "ready": False}
    try:
        return run_preflight(spec)
    except Exception as exc:
        return {"success": False, "ready": False, "error": scrub_error(exc)}
