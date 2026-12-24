# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""The publish export, run by the background render worker on a snapshot.

:func:`start` and its poll timer run in the app: they write the snapshot,
submit a ``publish`` job and report progress. :func:`run` is that job's body,
in the worker. ``common/render_worker`` owns the process: launch, crash retry,
timeout, cancellation and cleanup at quit.
"""

import json
import os

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_

logger = get_logger(__name__)

TIMEOUT_S = 1800.0
POLL_S = 0.25


def start(folder, scene, meshes, plans, animation, state, finished):
    """Snapshot the document and return; ``finished(outcome)`` is called later
    on the main thread with ``result``, ``error`` or ``cancelled``."""
    import bpy
    from mixar.modules.common.render_worker import snapshot, supervisor

    owner = state.publish_id
    out = os.path.join(folder, "result.json")
    record = snapshot.write("publish", background=True)
    try:
        job = supervisor.submit("publish", {
            "kind": "publish", "snapshot": record["path"], "images": record["images"],
            "scene": scene.name, "view_layer": getattr(bpy.context.view_layer, "name", ""),
            "params": {"folder": folder, "meshes": [obj.name for obj in meshes],
                       "materials": plans, "animation": animation},
            "out": out}, timeout_s=TIMEOUT_S, ready=lambda: snapshot.ready(record))
    except Exception:
        snapshot.remove_folder(record["folder"])
        raise
    snapshot.acquire(record)

    def poll():
        cancelled = state.cancel_requested or state.publish_id != owner
        if cancelled:
            supervisor.cancel(job)
            outcome = {"cancelled": True}
        else:
            reply = supervisor.poll(job)
            if reply["state"] in ("queued", "running"):
                _report_progress(folder, state)
                return POLL_S
            outcome = _outcome(reply, out, plans)
        supervisor.forget(job)
        snapshot.release(record)
        finished(outcome)
        return None

    bpy.app.timers.register(poll, first_interval=POLL_S, persistent=True)


def _report_progress(folder, state):
    try:
        with open(os.path.join(folder, "progress.json"), encoding="utf-8") as handle:
            progress = json.load(handle)
        done, total = progress["done"], max(1, progress["total"])
    except (OSError, ValueError, KeyError):
        return  # no shader textures to prepare, or not started yet
    state.set_status("EXPORTING", n_("Preparing shader textures ({done}/{total})…"),
                     0.02 + 0.6 * done / total, done=done, total=total)


def _outcome(reply, out, plans):
    kind = reply.get("error") or "worker_failed"
    if reply["state"] == "done":
        try:
            with open(out, encoding="utf-8") as handle:
                result = json.load(handle)
        except (OSError, ValueError) as exc:
            kind = type(exc).__name__
        else:
            if result.get("success"):
                return {"result": result}
            return {"error": "{message}", "args": {"message": result["error"]}}
    logger.warning("web_publish background export failed (%s)", kind)
    if plans and kind == "worker_job_failed":
        return {"error": n_("Could not prepare shader textures; publication stopped")}
    return {"error": n_("Publish failed ({kind})"), "args": {"kind": kind}}


def run(scene, view_layer, folder, meshes, materials, animation) -> dict:
    """Worker only: bake what ``materials`` needs and write the GLB, on the
    disposable snapshot. Returns the export result plus the manifest data."""
    import bpy
    from mixar.modules.space_mixie_chat.core.agent_export import scrub_error
    from mixar.modules.web_publish.constants import GLB_EXPORT_FILENAME
    from mixar.modules.web_publish.core import glb_export
    from mixar.modules.web_publish.core.publish_state import compute_sha256
    from mixar.modules.web_publish.core.shader_textures import bake_shader_textures

    if not bpy.app.background:
        raise RuntimeError("the publish export runs only in a background worker")
    glb_path = os.path.join(folder, GLB_EXPORT_FILENAME)
    # The bakes switch the window's scene, so show it there instead of pinning
    # it with an override.
    window = bpy.context.window or bpy.context.window_manager.windows[0]
    window.scene = scene
    window.view_layer = view_layer

    def progress(done, total):
        path = os.path.join(folder, "progress.json")
        with open(path + ".tmp", "w", encoding="utf-8") as handle:
            json.dump({"done": done, "total": total}, handle)
        os.replace(path + ".tmp", path)

    with bpy.context.temp_override(window=window):
        objects = [scene.objects[name] for name in meshes]
        meta = glb_export.collect_scene_meta(scene, objects)
        camera = glb_export.collect_camera_config(scene)
        if materials:
            bake_shader_textures(objects, materials, progress)
        try:
            result = glb_export.export_glb(glb_path, objects, animation, scene)
        except Exception as exc:  # the user sees why, without local paths
            return {"success": False, "error": scrub_error(exc)}
    verified = result.get("verification") or {}
    meta["textures"] = verified.get("images", meta["textures"])
    meta["triangles"] = verified.get("triangles", meta["triangles"])
    result.update(_publish_scene_meta=meta, _publish_camera_config=camera,
                  _publish_digest=compute_sha256(glb_path))
    return result
