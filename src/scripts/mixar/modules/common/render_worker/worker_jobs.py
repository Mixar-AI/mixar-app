# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Child side: run one job on a freshly loaded snapshot.

Each job loads its snapshot (``open_mainfile``), so no state of a previous job
(an inspection rig, a temporary export material) can leak into the next. The
job then runs the SAME client code the in-process path runs, with the
snapshot's copy of the user's scene as the context scene:

- ``preview``: ``preview_render.render_in_worker`` (engine, size, samples,
  device, geometry budget and the inspection rig exactly as the native job
  applies them; one synchronous render; the PNG).
- ``export``: ``export_package._export_in_process`` with the user's project
  folder standing in for the snapshot's.
- ``reference``: not a snapshot. ``reference_job`` opens another scene file
  read-only and inspects, renders or queries it (the context folder's
  scene references).

The result is a JSON file in the job folder; the protocol line only names it.
Errors leave as fixed codes or the exporter's own message, as in-process.

After every job the document is dropped (:func:`release_document`), so a warm
idle worker (``keep_warm``) holds its engines and shader caches, not a second
copy of the user's file.
"""

import json
import os
import time

import bpy


def restore_images(manifest_path: str) -> int:
    """Put the pixels of the parent's unsaved images back after the load."""
    if not manifest_path or not os.path.isfile(manifest_path):
        return 0
    import numpy as np

    folder = os.path.dirname(manifest_path)
    with open(manifest_path, encoding="utf-8") as handle:
        entries = json.load(handle)
    restored = 0
    for entry in entries:
        image = bpy.data.images.get(entry["name"])
        if image is None:
            continue
        width, height, channels = int(entry["width"]), int(entry["height"]), int(entry["channels"])
        try:
            if tuple(image.size) != (width, height) or not image.has_data or image.channels != channels:
                # The file on disk is missing or another size: hold the pixels as generated.
                image.source = "GENERATED"
                image.generated_width, image.generated_height = width, height
                image.use_generated_float = bool(entry.get("float"))
            path = os.path.join(folder, entry["file"])
            if entry.get("dtype") == "uint8":
                buffer = np.fromfile(path, dtype=np.uint8).astype(np.float32)
                buffer *= np.float32(1.0 / 255.0)  # Blender's own byte -> float
            else:  # float32, and every manifest written before ``dtype``
                buffer = np.fromfile(path, dtype=np.float32)
            if buffer.size != width * height * channels or image.channels != channels:
                continue
            image.pixels.foreach_set(buffer)
            image.update()
            restored += 1
        except (RuntimeError, ValueError, TypeError, AttributeError, OSError):
            continue
    return restored


#: What guardedalloc prints (to stderr) for an allocation the system refused.
_ALLOC_FAILED_LINE = b"Malloc returns null: len=1099511627776 in qa_crash_hook, total 0\n"


def _crash_now(mode="segv"):
    """A real native access violation, like the crashes the worker guards against.
    ``mode`` ``"oom"``: after the allocator's failure line, as a worker that ran
    out of memory crashes (Blender then writes through the null pointer).

    A plain memory read in ``_ctypes``' own code, not a foreign call: on Windows
    ctypes wraps foreign calls (``string_at``) in SEH and raises ``OSError``
    instead of crashing, and ``faulthandler._sigsegv()`` is a CRT ``raise()``
    that ``_exit(3)``s under ``SIG_DFL`` without reaching Blender's filter. This
    read is ``SIGSEGV`` on POSIX and ``EXCEPTION_ACCESS_VIOLATION`` on Windows,
    so faulthandler dumps and Blender's handler writes ``*.crash.txt``.
    """
    import ctypes
    if mode == "oom":
        os.write(2, _ALLOC_FAILED_LINE)
    return ctypes.c_int.from_address(8).value


def _context(job):
    scene = bpy.data.scenes.get(str(job.get("scene") or ""))
    if scene is None:
        raise LookupError("scene_unavailable")
    view_layer = scene.view_layers.get(str(job.get("view_layer") or "")) or scene.view_layers[0]
    return scene, view_layer


_INSPECTION_CODES = {'inspection_mode_unsupported', 'inspection_view_unsupported',
                     'inspection_focus_not_found', 'inspection_mark_unavailable'}


def _invalid_face_indices(mesh):
    """Check the spans and position lookups used by normals_calc_faces.

    Reads through Blender's raw buffer paths: ``loop_start`` is unsigned in RNA,
    so it is read into a C unsigned buffer and reinterpreted, and the corner
    vertices come from the ``.corner_vert`` attribute. ``MeshLoop.vertex_index``
    has no raw access (~0.4 s per 2M faces)."""
    faces = mesh.polygons
    if not len(faces):
        return False
    import numpy as np

    corners = len(mesh.loops)
    offsets = np.empty(len(faces) + 1, dtype=np.uintc)
    faces.foreach_get("loop_start", offsets[:-1])
    offsets = offsets.view(np.intc)
    offsets[-1] = corners
    if (offsets[0] != 0 or offsets.min() < 0 or np.any(np.diff(offsets) < 3)
            or int(offsets[-2]) + faces[-1].loop_total != corners):
        return True
    del offsets

    indices = np.empty(corners, dtype=np.intc)
    mesh.attributes[".corner_vert"].data.foreach_get("value", indices)
    return indices.min() < 0 or indices.max() >= len(mesh.vertices)


def _rendered_meshes(scene):
    """The meshes of the scene's objects, collection instances included, once
    per datablock: never another scene's or an orphan's."""
    meshes, seen, todo = {}, set(), list(scene.objects)
    while todo:
        obj = todo.pop()
        if obj in seen:
            continue
        seen.add(obj)
        if obj.type == "MESH":
            meshes[obj.data] = None
        if obj.instance_type == "COLLECTION" and obj.instance_collection is not None:
            todo.extend(obj.instance_collection.all_objects)
    return list(meshes)


def _repair_preview_meshes(scene):
    # Full validation can remove coincident faces, so reserve it for unsafe
    # topology in this disposable copy.
    repaired = 0
    for mesh in _rendered_meshes(scene):
        if _invalid_face_indices(mesh):
            mesh.validate()
            if _invalid_face_indices(mesh):
                raise RuntimeError("invalid_mesh_topology")
            repaired += 1
    return repaired


def render_preview(context, scene, view_layer, key="", width=0, height=0, engine="",
                   max_faces=0, inspection=None, use_gpu=None) -> dict:
    """The preview job on the snapshot: ``preview_render._configure`` (engine,
    size, samples, device, budget, inspection rig) applied to the scene itself
    (the snapshot is disposable: no private copy, nothing to restore), one
    synchronous render, the PNG via ``preview_render._read_png``. Returns the
    keys ``preview_render._finish`` publishes, minus what only the app knows
    (``preview_render._poll_worker`` adds those).

    Only ever in a worker: a synchronous render in the app would hold its main
    thread for the whole render (tests/test_render_job_guard.py)."""
    import base64
    from mixar.modules.space_mixie_chat.core import preview_render as pr

    if not bpy.app.background:
        raise RuntimeError("render_preview runs only in a background worker")
    job = {"inspection": None}

    def set_value(owner, name, value):
        setattr(owner, name, value)

    info = {}
    try:
        repaired = _repair_preview_meshes(scene)
        scene.render.use_persistent_data = False
        if inspection is not None:
            # As render_scene.create does for an inspection copy: the rig owns the look.
            scene.render.use_compositing = False
            scene.render.use_sequencer = False
        info = pr._configure(context, scene, scene, set_value, job, width, height, engine,
                             max_faces, inspection, use_gpu=use_gpu)
        if repaired:
            info["repaired_meshes"] = repaired
        kwargs = {"write_still": False, "scene": scene.name}
        if scene.render.use_single_layer:
            kwargs["layer"] = view_layer.name
        ret = bpy.ops.render.render(**kwargs)
        if "FINISHED" not in ret:
            raise RuntimeError("async_render_not_started")
        pixels = pr._read_png(scene)
        result = {"job_id": key, "status": "done", "render": info,
                  "image_url": "data:image/png;base64," + base64.b64encode(pixels).decode("ascii")}
    except Exception as exc:
        text = str(exc)
        code = (text if text in _INSPECTION_CODES or text in ("image_too_large", "invalid_mesh_topology")
                else "preview_image_unavailable" if text == "missing_pixels"
                else "async_render_unavailable")
        result = {"job_id": key, "status": "failed", "error": code,
                  "render": info or pr._render_info(scene)}
    if job["inspection"] is not None:
        job["inspection"].finish(result)
    return result


def _run_preview(job, scene, view_layer):
    from . import metal_cache

    params = dict(job.get("params") or {})
    # Only the app knows the live preference, which may be unsaved.
    if job.get("auto_device") is True and metal_cache.cold_preview(params):
        params["use_gpu"] = False
    with bpy.context.temp_override(scene=scene, view_layer=view_layer):
        return render_preview(bpy.context, scene, view_layer, **params)


def _run_export(job, scene, view_layer):
    from mixar.modules.space_mixie_chat.core import export_package
    params = dict(job.get("params") or {})
    kwargs = dict(params.get("kwargs") or {})
    export_package.set_project_folder(params.get("project_dir") or "")
    export_package.set_telemetry_enabled(False)
    with bpy.context.temp_override(scene=scene, view_layer=view_layer):
        try:
            result = export_package._export_in_process(**kwargs)
            result["success"] = True
        except Exception as exc:  # the backend's own wrapper shape
            result = {"success": False, "error": type(exc).__name__ + ": " + str(exc)}
    return result


def release_document() -> float:
    """Drop the job's document: an idle worker then holds only its engines.
    Runs after the result was reported, so it never delays a reply. Seconds."""
    started = time.perf_counter()
    try:
        bpy.ops.wm.read_homefile(use_empty=True)
    except Exception:
        import traceback
        traceback.print_exc()  # to the worker log only
    return round(time.perf_counter() - started, 3)


def _run_snapshot_job(job, started, seconds):
    bpy.ops.wm.open_mainfile(filepath=str(job["snapshot"]), load_ui=False)
    restore_images(str(job.get("images") or ""))
    seconds["load"] = round(time.perf_counter() - started, 3)
    scene, view_layer = _context(job)
    if job.get("crash") in ("segv", "oom"):
        _crash_now(job["crash"])
    phase = time.perf_counter()
    if job.get("kind") == "preview":
        result = _run_preview(job, scene, view_layer)
    elif job.get("kind") == "export":
        result = _run_export(job, scene, view_layer)
    elif job.get("kind") == "publish":
        from mixar.modules.web_publish.core import shader_export
        result = shader_export.run(scene, view_layer, **dict(job.get("params") or {}))
    else:
        raise ValueError("unknown_job_kind")
    seconds["run"] = round(time.perf_counter() - phase, 3)
    return result


def run(job: dict) -> dict:
    """Run one job; returns ``{"ok", "out", "error", "seconds"}``."""
    started = time.perf_counter()
    seconds = {}
    out = str(job.get("out") or "")
    try:
        if job.get("kind") == "reference":
            from . import reference_job
            result = reference_job.run(job, seconds, _crash_now)
        else:
            result = _run_snapshot_job(job, started, seconds)
        with open(out, "w", encoding="utf-8") as handle:
            json.dump(result, handle)
        seconds["total"] = round(time.perf_counter() - started, 3)
        return {"ok": True, "out": out, "seconds": seconds}
    except LookupError:
        return {"ok": False, "error": "scene_unavailable", "seconds": seconds}
    except Exception:
        import traceback
        traceback.print_exc()  # to the worker log only
        return {"ok": False, "error": "worker_job_failed", "seconds": seconds}
