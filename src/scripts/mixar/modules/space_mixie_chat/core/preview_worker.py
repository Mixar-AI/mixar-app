# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Preview submission, replies and native fallback. All entry points run on the UI thread."""
import time

from . import render_device, render_scene
from .preview_settings import _render_info

# Keep render threads and the denoiser isolated from edits that can free their scene.
# A worker that never starts can fall back to native. A job that crashes the
# worker twice would likely crash the app too, so it fails without a native retry.
# Allow cleanup time after the deferred preview deadline.
WORKER_TIMEOUT_S = 270.0


def _jobs_dir() -> str:
    import os
    from mixar.modules.common.render_worker import supervisor
    folder = os.path.join(supervisor.root_dir(), "jobs")
    os.makedirs(folder, exist_ok=True)
    return folder


def submit(context, key, source, session, args, revision, flush, jobs_dir, diagnostics):
    """Hand the job to a worker; None when this call must run in-process (no
    worker, or no memory for the worker's copy of the document)."""
    try:
        from mixar.modules.common.render_worker import memory, snapshot, supervisor
        if not supervisor.available() or not memory.worker_fits("preview"):
            return None
    except Exception:
        return None
    import os
    started = time.monotonic()
    view_layer = getattr(context, "view_layer", None)
    try:
        record = snapshot.write_or_reuse(
            "preview", lambda: snapshot.fingerprint(source, revision()), flush,
            background=True)
    except Exception:
        # A snapshot that cannot be written (disk full, a save refused) leaves
        # the in-process job, exactly as before the worker existed.
        return None
    out = os.path.join(jobs_dir(), "preview-%s.json" % key)
    params = dict(args, key=key, use_gpu=render_device.use_gpu())
    try:
        job_id = supervisor.submit("preview", {
            "kind": "preview", "snapshot": record["path"], "images": record["images"],
            "scene": source.name, "view_layer": getattr(view_layer, "name", ""),
            "params": params, "out": out, "auto_device": render_device.preference() == "AUTO"},
            timeout_s=WORKER_TIMEOUT_S, ready=lambda: snapshot.ready(record))
    except Exception:
        snapshot.release(record)
        return None
    snapshot.acquire(record)
    info = _render_info(source)
    job = {"key": key, "scene": source, "settings": [], "started_at": started,
            "revision": revision(), "finishing": False, "scene_session": session,
            "render": info, "reservation": None, "render_scene": None, "worker": job_id,
            "snapshot": record, "out": out, "args": args,
            "view_layer": getattr(view_layer, "name", "")}
    diagnostics.clear()
    diagnostics.update({"key": key, "job": job_id, "state": "running",
                         "snapshot_bytes": record["bytes"], "snapshot_reused": record["reused"],
                         "snapshot_save_s": record["save_s"], "snapshot_images_s": record["images_s"],
                         "dirty_images": record["image_count"],
                         "start_s": round(time.monotonic() - started, 4)})
    return job


def _drop_worker_job(job):
    try:
        from mixar.modules.common.render_worker import snapshot, supervisor
        supervisor.cancel(job["worker"])
        supervisor.forget(job["worker"])
        snapshot.release(job["snapshot"])
    except Exception:
        pass


def _forget_worker_snapshots():
    try:
        from mixar.modules.common.render_worker import snapshot
        snapshot.invalidate()
    except Exception:
        pass


def fallback_native(job, bpy, document_window, start_native, render_info):
    """The worker never started: run this call's job in-process after all.

    This runs from a timer tick, after the script's routing pin was released,
    so the document window shows whatever tab the user is on. A scene no
    window shows must never be rendered (or be the context of ``bpy.ops``):
    its evaluation crashed in deg copy-on-eval. On the user's own tab the job
    runs as an unrouted script's would. On a background tab it runs the way a
    routed script's job does: the window is pinned to the source for the setup
    (the private copy, the inspection rig), put back on the user's tab before
    the invoke, and the copy renders by name with that tab as the context.
    When that order is impossible (no private copy for this scene, or the
    user's tab is on another frame, which the operator would copy onto the
    render), the call fails with ``render_scene_not_shown``."""
    source = job["scene"]
    try:
        _ = source.name
    except ReferenceError:
        return {"job_id": job["key"], "status": "failed", "error": "scene_unavailable",
                "scene_session": job["scene_session"]}
    win = document_window()
    if win is None:
        return {"job_id": job["key"], "status": "failed", "error": "camera_and_window_required",
                "scene_session": job["scene_session"]}
    shown = win.scene
    if shown == source:
        overrides = {"window": win, "scene": source}
        layer = source.view_layers.get(job.get("view_layer") or "")
        if layer is not None:
            overrides["view_layer"] = layer
        with bpy.context.temp_override(**overrides):
            return start_native(bpy.context, job["key"], source, job["scene_session"], win,
                                 **job["args"])
    copied = job["args"].get("inspection") is not None or render_scene.isolate_final(source)
    if shown is None or not copied or shown.frame_current != source.frame_current:
        return {"job_id": job["key"], "status": "failed", "error": "render_scene_not_shown",
                "scene_session": job["scene_session"], "render": render_info(source)}

    def release(src, scene):
        if scene is src:
            # Never invoke on a scene the window will stop showing after it.
            raise RuntimeError("render_scene_not_shown")
        win.scene = shown
        return True

    win.scene = source
    try:
        with bpy.context.temp_override(window=win):
            return start_native(bpy.context, job["key"], source, job["scene_session"], win,
                                 release_window=release, **job["args"])
    finally:
        # A setup that failed before the invoke: the user's tab, as it was.
        # (A started job already has it back: release ran before the invoke.)
        try:
            if win.scene != shown and not bpy.app.is_job_running("RENDER"):
                win.scene = shown
        except (ReferenceError, RuntimeError):
            pass


def finish(job, state, diagnostics, revision, fallback, publish):
    """Advance a worker job; the running reply, or None once it is terminal and
    published (``poll`` then reads the record)."""
    import json
    import os
    from mixar.modules.common.render_worker import snapshot, supervisor
    key = job["key"]
    supervisor.forget(job["worker"])
    snapshot.release(job["snapshot"])
    diagnostics.update(state=state["state"], error=state.get("error", ""),
                        attempts=state.get("attempts"), pid=state.get("pid"),
                        retried_after_crash=state.get("retried_after_crash"),
                        worker_seconds=state.get("seconds"),
                        elapsed_s=round(time.monotonic() - job["started_at"], 3))
    if state["state"] == "failed" and state.get("error") == "worker_unavailable":
        diagnostics["fallback"] = "in_process"
        value = fallback(job)
        if value.get("status") != "running":
            publish(key, value)
            return value
        return value
    result = None
    if state["state"] == "done":
        try:
            with open(state["out"], encoding="utf-8") as handle:
                result = json.load(handle)
        except (OSError, ValueError):
            result = None
        try:
            os.remove(state["out"])
        except OSError:
            pass
    if not isinstance(result, dict):
        error = {"worker_crashed": "render_worker_crashed",
                 "worker_timeout": "preview_timeout"}.get(state.get("error"),
                                                          "async_render_unavailable")
        result = {"job_id": key, "status": "failed", "error": error,
                  "render": dict(job["render"])}
        if job["args"].get("inspection") is not None:
            result["success"] = False
    result.update(job_id=key, render_revision=job["revision"],
                  scene_session=job["scene_session"], scene_revision=revision())
    if result.get("status") == "done":
        result["scene_advanced"] = revision() != job["revision"]
    result["render"] = dict(result.get("render") or job["render"],
                            elapsed_seconds=round(time.monotonic() - job["started_at"], 3))
    publish(key, result)
    return None

