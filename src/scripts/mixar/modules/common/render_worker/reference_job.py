# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Child side of a ``reference`` job: another scene file, opened read-only.

The parent (``context_folder/core/reference.py``) sends the path of a .mixar /
.blend the user attached as context. The worker opens THAT file (never a
snapshot of the user's document) with its scripts off, runs one op and drops
it again (``worker_jobs.release_document``):

- ``inspect``: ``reference_inspect.summarize``, a bounded summary.
- ``view``: ``worker_jobs.render_preview``, the preview job's own render, from
  a named camera, framing a named object or collection (the inspection rig),
  or from the scene's camera (the rig's hero view when it has none).
- ``query``: an agent script through the agent's own ``ScriptExecutor`` (the
  sandboxed builtins, bpy and imports, the AST guard, the stop checks), with
  the raw-script time limit. The document is first saved as a copy in this
  worker's temp folder and continues as that copy, so a save the script makes,
  or a cache it writes beside the file, lands there and never beside the
  reference; every change is thrown away with the document. ``output``,
  ``result`` and an error message leave without an absolute local path: the
  reference's own file and folder, the copy, every file-backed datablock's
  ``filepath`` (stored and resolved) and the home folder are cut to basenames,
  then any absolute path left (a traceback line) is cut to its last part.

Nothing here saves the reference or writes next to it (``--background`` runs
no autosave timer). Errors are ``{"success": False, "error": {code, message}}``
with no path.
"""

import json
import os
import re
import shutil
import tempfile
import time

import bpy

#: The raw-script budget (``script_time_limit.MAX_BUDGET_S`` is 180 s) cut to
#: fit inside the job's own bound.
QUERY_TIME_LIMIT_S = 120.0
QUERY_TOOL = "query_folder_scene"
MAX_QUERY_OUTPUT_CHARS = 20000
MAX_QUERY_RESULT_CHARS = 60000
VIEW_WIDTH, VIEW_HEIGHT = 768, 576
# Any absolute path left after the known ones (a traceback line, a path the
# script built itself): POSIX, drive-letter or UNC, kept as its last part.
_ABSOLUTE_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|/)(?:[^\s'\"<>|*?\\/]+[\\/])+([^\s'\"<>|*?\\/]*)")
# Datablocks whose ``filepath`` a script could print.
_FILE_BLOCKS = ("images", "libraries", "movieclips", "sounds", "cache_files", "volumes", "fonts")


class JobError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _error(code: str, message: str) -> dict:
    return {"success": False, "error": {"code": code, "message": message}}


def _open(path: str) -> None:
    try:
        # use_scripts=False: a file from anywhere runs none of its own Python.
        status = bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)
        if "FINISHED" not in status:
            raise RuntimeError("Scene open cancelled")
    except RuntimeError as exc:
        raise JobError("reference_unreadable", "That scene file could not be opened "
                       "(damaged, saved by a newer Mixar, or not enough memory)") from exc


def _scene_with(objects):
    """The file's active scene if it holds one of ``objects``, else the first
    scene that does, else the active scene."""
    scenes = [bpy.context.scene, *bpy.data.scenes]
    for scene in scenes:
        if scene is not None and any(obj.name in scene.objects for obj in objects):
            return scene
    return bpy.context.scene or bpy.data.scenes[0]


def _target_objects(name: str) -> list:
    obj = bpy.data.objects.get(name)
    if obj is not None:
        return [obj, *obj.children_recursive]
    collection = bpy.data.collections.get(name)
    if collection is not None:
        return list(collection.all_objects)
    raise JobError("target_not_found", f"No object or collection called {name!r} in that file")


def _view(params: dict) -> dict:
    from .worker_jobs import render_preview

    camera, target = str(params.get("camera") or ""), str(params.get("target") or "")
    scene = bpy.context.scene or bpy.data.scenes[0]
    rig = {"view": "hero", "shading": "material", "width": VIEW_WIDTH, "height": VIEW_HEIGHT}
    inspection = None
    if camera:
        obj = bpy.data.objects.get(camera)
        if obj is None or obj.type != "CAMERA":
            raise JobError("camera_not_found", f"No camera called {camera!r} in that file")
        scene = _scene_with([obj])
        scene.camera = obj  # the document is disposable
    elif target:
        objects = _target_objects(target)
        scene = _scene_with(objects)
        inspection = dict(rig, focus_objects=[obj.name for obj in objects][:500], include_touching=False)
    elif scene.camera is None:
        inspection = rig
    view_layer = scene.view_layers[0]
    with bpy.context.temp_override(scene=scene, view_layer=view_layer):
        result = render_preview(bpy.context, scene, view_layer, key="reference", inspection=inspection)
    if result.get("status") != "done":
        raise JobError("render_failed", f"That scene could not be rendered ({result.get('error') or 'failed'})")
    render = result.get("render") or {}
    image = result.get("image_base64") or str(result.get("image_url") or "").split(",", 1)[-1]
    return {"success": True, "image_base64": image, "mime": "image/png",
            "width": render.get("width"), "height": render.get("height"), "engine": render.get("engine"),
            "scene": scene.name, "camera": camera or (scene.camera.name if inspection is None else None),
            "target": target or None}


def _local_paths(reference: str) -> list:
    """``[(form, replacement)]``, longest first: every path the reference's
    document could print (its own file and folder, the copy it runs as, each
    file-backed datablock's stored and absolute ``filepath``) as the file's
    basename, a folder as nothing."""
    pairs = {}

    def add(path, folder=False):
        if not path or path in ("//", "/"):
            return
        for form in {path, os.path.abspath(path) if not path.startswith("//") else path,
                     os.path.realpath(path) if not path.startswith("//") else path}:
            if not folder:
                pairs[form] = os.path.basename(form.rstrip("/\\"))
                continue
            form = form.rstrip("/\\")
            for spelled in (form + "/", form + "\\", form):  # a file under it keeps its own name
                pairs[spelled] = ""

    for path in (reference, bpy.data.filepath):
        add(path)
        add(os.path.dirname(path), folder=True)
    for kind in _FILE_BLOCKS:
        for block in getattr(bpy.data, kind, ()):
            stored = str(getattr(block, "filepath", "") or "")
            if stored:
                add(stored)
                resolved = bpy.path.abspath(stored, library=getattr(block, "library", None))
                add(resolved)
                add(os.path.dirname(resolved), folder=True)
    add(os.path.expanduser("~"), folder=True)
    return sorted(pairs.items(), key=lambda pair: len(pair[0]), reverse=True)


def _scrub(value, paths):
    """``value`` (text, or a JSON value) with no absolute local path in it."""
    if isinstance(value, str):
        for form, replacement in paths:
            value = value.replace(form, replacement)
        return _ABSOLUTE_PATH.sub(lambda match: match.group(1), value)
    if isinstance(value, list):
        return [_scrub(item, paths) for item in value]
    if isinstance(value, dict):
        return {key: _scrub(item, paths) for key, item in value.items()}
    return value


def _query(params: dict, reference: str) -> dict:
    from mixar.modules.space_mixie_chat.core.executor import ScriptExecutor
    from mixar.modules.space_mixie_chat.core.executor_result import sanitize_value

    folder = tempfile.mkdtemp(prefix="mixar_reference_")
    try:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(folder, "reference.blend"), copy=False,
                                    compress=False, relative_remap=True)
        opened = _local_paths(reference)  # what the script could read...
        outcome = ScriptExecutor().execute(str(params.get("script") or ""), push_undo=False,
                                           tool_name=QUERY_TOOL, time_limit_s=QUERY_TIME_LIMIT_S)
        # ...and what it may have pointed the document at since.
        paths = sorted(set(opened) | set(_local_paths(reference)), key=lambda pair: len(pair[0]), reverse=True)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    output = _scrub(outcome.output or "", paths)
    result = {"success": bool(outcome.success), "output": output[:MAX_QUERY_OUTPUT_CHARS],
              "output_truncated": len(output) > MAX_QUERY_OUTPUT_CHARS}
    if not outcome.success:
        result["error"] = {"code": "query_failed",
                           "message": _scrub(str(outcome.error or "The script failed"), paths)[:2000]}
        return result
    if outcome.return_value is not None:
        value = _scrub(json.loads(json.dumps(sanitize_value(outcome.return_value), default=str)), paths)
        text = json.dumps(value)
        result["result"] = value if len(text) <= MAX_QUERY_RESULT_CHARS else text[:MAX_QUERY_RESULT_CHARS]
    return result


def run(job: dict, seconds: dict, crash) -> dict:
    """Open the reference, run ``params.op``; the result dict (never raises
    for a file or op problem)."""
    started = time.perf_counter()
    params = dict(job.get("params") or {})
    path = str(job.get("snapshot") or "")
    try:
        _open(path)
        seconds["load"] = round(time.perf_counter() - started, 3)
        if job.get("crash") in ("segv", "oom"):
            crash(job["crash"])
        phase = time.perf_counter()
        op = params.get("op")
        if op == "inspect":
            from .reference_inspect import summarize
            result = summarize(os.path.basename(path), os.path.getsize(path))
        elif op == "view":
            result = _view(params)
        elif op == "query":
            result = _query(params, path)
        else:
            raise JobError("unknown_op", "This Mixar build does not know that scene file operation")
        seconds["run"] = round(time.perf_counter() - phase, 3)
        return result
    except JobError as exc:
        return _error(exc.code, exc.message)
