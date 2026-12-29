# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Asynchronous agent previews. See docs/render-job-contract.md."""

import base64
import re
import tempfile
import time

import bpy
from bpy.app.handlers import persistent

from mixar.modules.common.render_coordinator import core as render_slot

from . import inspection_job, preview_settings, preview_worker, render_device, render_scene
from .inspection_job import _release_route_pin
from .preview_settings import (
    MAX_EDGE_PX, FINAL_MAX_EDGE_PX, CYCLES_FINAL_SAMPLE_CAP, PNG_COMPRESSION, _apply_resolution,
    _render_info,
)
from .preview_worker import _jobs_dir, _drop_worker_job, _forget_worker_snapshots

RESULTS_NS = "mixie_agent_preview"
# Bound encoded results independently of dimensions: noisy frames can be much
# larger than typical previews. Base64 still fits under the 16 MiB WS limit.
MAX_PNG_BYTES = 8_000_000
MAX_RESULTS = 4
LOST_AFTER_S = 2.0
_job = None        # the ONE in-flight job dict, main thread only
_revision = 0      # viewport updates and agent shader writes
_records = {}      # key -> terminal result, bounded to MAX_RESULTS


def _scene_session(scene) -> str:
    try:
        return getattr(scene, "mixie_session_id", "") or scene.get("mixie_session_id") or ""
    except Exception:
        return ""


@persistent
def _changed(_scene, depsgraph):
    global _revision
    if depsgraph.mode != "VIEWPORT":
        return
    # ID-type notifications include private allocations absent from this graph.
    native = inspection_job.inspection_capture._native()
    if native:
        changed = native("changed", 0, depsgraph)
    else:
        changed = any(not getattr(getattr(getattr(update, "id", None), "original", None),
                                  "is_runtime_data", False) for update in depsgraph.updates)
    if changed:
        _revision += 1


def note_shader_write():
    """A private workspace shader can change without a viewport update."""
    global _revision
    _revision += 1


def _publish(key, value):
    _records[key] = value
    while len(_records) > MAX_RESULTS:
        del _records[next(iter(_records))]
    bpy.app.driver_namespace[RESULTS_NS] = _records


def _restore(job):
    if job.get("render_scene") is not None and job.get("inspection") is not None:
        render_scene.remove_inspection(job["render_scene"], job["inspection"])
        return
    entries = list(reversed(job["settings"]))
    # Blender filters file_format by media_type: a video scene's FFMPEG is only
    # accepted once media_type is back to VIDEO, so that entry goes first.
    entries.sort(key=lambda entry: entry[1] != "media_type")
    for owner, name, original, applied in entries:
        try:
            # Preserve a user's new setting if it changed while the job ran.
            if getattr(owner, name) == applied:
                setattr(owner, name, original)
        except (ReferenceError, RuntimeError, AttributeError, TypeError):
            pass
    if job.get('inspection') is not None:
        job['inspection'].cleanup()
    render_scene.remove(job.get('render_scene'))
    _flush_view_layer()


def _remove_render_handlers():
    for handlers, callback in ((bpy.app.handlers.render_complete, _complete),
                               (bpy.app.handlers.render_cancel, _cancelled)):
        if callback in handlers:
            handlers.remove(callback)


def _read_png(scene) -> bytes:
    image = bpy.data.images.get("Render Result")
    # Blender can release the image buffer while the render still owns its
    # pixels. save_render is the availability check in both GUI and background.
    if image is None:
        raise RuntimeError("missing_pixels")
    with tempfile.TemporaryDirectory(prefix="mixar_preview_") as folder:
        path = folder + "/preview.png"
        settings = scene.render.image_settings
        fmt, compression = settings.file_format, settings.compression
        try:
            if fmt != "PNG":
                settings.file_format = "PNG"
            if compression != PNG_COMPRESSION:
                settings.compression = PNG_COMPRESSION
            try:
                image.save_render(path, scene=scene)
            except Exception as exc:
                # Blender's message names the image and the path; keep the code.
                raise RuntimeError("missing_pixels") from exc
        finally:
            if fmt != "PNG":
                settings.file_format = fmt
            if compression != PNG_COMPRESSION:
                settings.compression = compression
        try:
            with open(path, "rb") as handle:
                pixels = handle.read(MAX_PNG_BYTES + 1)
        except OSError as exc:
            raise RuntimeError("missing_pixels") from exc
    if not pixels:
        raise RuntimeError("missing_pixels")
    if len(pixels) > MAX_PNG_BYTES:
        raise RuntimeError("image_too_large")
    return pixels


def _finish(key, completed, lost=False):
    """Main-thread completion: read pixels, restore settings, publish."""
    global _job
    if _job is None or _job["key"] != key:
        return None
    # render_complete precedes WM job teardown. Do not read Render Result early.
    if not lost and bpy.app.is_job_running("RENDER"):
        return 0.1
    job = _job
    projection_failed = False
    if completed and (rig := job.get("inspection")) is not None:
        try:
            getattr(rig, "project", lambda: None)()
            if getattr(rig, "pending", lambda: False)():
                return 0.02
        except Exception:
            projection_failed = True
    render_slot.phase(job["reservation"], "finalizing")
    scene = job["scene"]
    result = {"job_id": key, "status": "lost" if lost else "cancelled",
              "render_revision": job["revision"], "scene_session": job["scene_session"]}
    try:
        if projection_failed:
            result.update(status="failed", error="scene_unavailable")
        elif completed:
            pixels = _read_png(scene)
            result.update(status="done", scene_advanced=_revision != job["revision"],
                          image_url="data:image/png;base64,"
                          + base64.b64encode(pixels).decode("ascii"))
    except Exception as exc:
        # Errors can embed local temp paths. Only fixed codes leave this module.
        code = "image_too_large" if str(exc) == "image_too_large" else "preview_image_unavailable"
        result.update(status="failed", error=code)
    finally:
        try:
            try:
                try:
                    if job.get('inspection') is not None:
                        result['render'] = job['render']
                        job['inspection'].finish(result)
                finally:
                    _restore(job)
            except Exception:
                result.update(status="failed", error="scene_unavailable")
                result.pop("image_url", None)
                result.pop("image_base64", None)
            _job = None
            _remove_render_handlers()
            result["scene_revision"] = _revision
            elapsed = time.monotonic() - job.get("prepared_at", job["started_at"])
            result["render"] = dict(job["render"], elapsed_seconds=round(elapsed, 3))
            _publish(key, result)
        finally:
            render_slot.release(job["reservation"])

    return None


def _schedule(completed):
    # Called on Blender's render job thread: touch plain Python state only,
    # then schedule the RNA/image work on a main-loop timer.
    job = _job
    if job is not None:
        job["finishing"] = True
        job["completed"] = completed
        key = job["key"]
        bpy.app.timers.register(lambda: _finish(key, completed), first_interval=0.1)


@persistent
def _complete(_scene, _depsgraph=None):
    _schedule(True)


@persistent
def _cancelled(_scene, _depsgraph=None):
    _schedule(False)


def _detach_job():
    global _job
    job, _job = _job, None
    _remove_render_handlers()
    if job is None:
        return
    if job.get("preparing"):
        inspection_job.abandon(job)
    elif job.get("worker"):
        _drop_worker_job(job)
    else:
        render_slot.release(job["reservation"])


@persistent
def _before_exit(_user_exit):
    # WM owns live render data through the native join. No RNA cleanup here.
    try:
        if _job and (_job.get("preparing") or _job.get("inspection") is not None):
            _detach_job()
    finally:
        inspection_job.inspection_capture.shutdown()


@persistent
def _before_load(_unused, _extra=None):
    global _revision
    _detach_job()
    _forget_worker_snapshots()
    _revision += 1
    _records.clear()


@persistent
def _sweep_render_scenes(*_args):
    """Remove restored private scenes and their rigs, except the live job."""
    try:
        render_scene.sweep(keep=_job.get('render_scene') if _job is not None else None)
    except Exception:
        pass


@persistent
def _before_undo(*_args):
    """Settle after WM_jobs_kill_all, before undo invalidates the rig IDs."""
    global _job
    if _job is not None and _job.get("preparing"):
        inspection_job.abandon(_job)
        _publish(_job["key"], inspection_job.cancelled(_job))
        _job = None
    if _job is not None and not _job.get("worker"):
        # A worker job renders its own snapshot: undo changes nothing it uses.
        pending = getattr(_job.get("inspection"), "pending", lambda: False)()
        _finish(_job["key"], _job.get("completed", False) and not pending)


def _install():
    for handlers, callback in ((bpy.app.handlers.depsgraph_update_post, _changed),
                               (bpy.app.handlers.exit_pre, _before_exit),
                               (bpy.app.handlers.load_pre, _before_load),
                               (bpy.app.handlers.load_post, _sweep_render_scenes),
                               (bpy.app.handlers.undo_pre, _before_undo),
                               (bpy.app.handlers.redo_pre, _before_undo),
                               (bpy.app.handlers.undo_post, _sweep_render_scenes),
                               (bpy.app.handlers.redo_post, _sweep_render_scenes)):
        if callback not in handlers:
            handlers.append(callback)


def poll(key):
    """Read-only state delivery, including changes since render completion."""
    if _job is not None and _job["key"] == key and _job.get("worker"):
        running = _poll_worker(_job)
        if running is not None:
            return running
    elif _job is not None and _job["key"] == key:
        if (not _job.get("preparing") and not _job["finishing"]
                and time.monotonic() - _job["started_at"] > LOST_AFTER_S
                and not bpy.app.is_job_running("RENDER")):
            _finish(key, False, lost=True)  # completion was lost: self-heal
        else:
            return {"job_id": key, "status": "running", "render_revision": _job["revision"],
                    "scene_session": _job["scene_session"], "render": dict(_job["render"])}
    value = dict(_records.get(key) or {"job_id": key, "status": "lost"})
    if value.get("status") == "done" and value.get("scene_revision") != _revision:
        value["scene_advanced"] = True
    return value


def _apply_settings(*args, **kwargs):
    return preview_settings._apply_settings(render_device, *args, **kwargs)


def _configure(*args, **kwargs):
    return preview_settings._configure(render_device, *args, **kwargs)


def start(context, key, width=0, height=0, engine="", max_faces=0, inspection=None):
    """Start once per key. Large inspections skip whole-document worker saves."""
    global _job
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
        return {"job_id": str(key)[:64], "status": "failed", "error": "invalid_job_id"}
    _install()
    if key in _records or (_job is not None and _job["key"] == key):
        return poll(key)  # never restart a job the backend already has
    if _job is not None:
        poll(_job["key"])  # recover a lost completion before deciding it is busy
    if _job is not None or render_slot.busy():
        return {"job_id": key, "status": "busy", "error": "another_render_running"}
    source = context.scene
    if source is None:
        return {"job_id": key, "status": "failed", "error": "scene_unavailable"}
    session = _scene_session(source)
    win = context.window or next(iter(context.window_manager.windows), None)
    if (source.camera is None and inspection is None) or win is None or bpy.app.background:
        return {"job_id": key, "status": "failed", "error": "camera_and_window_required",
                "scene_session": session, "render": _render_info(source)}
    args = {"width": width, "height": height, "engine": engine, "max_faces": max_faces,
            "inspection": inspection}
    if inspection_job.large(bpy, inspection):
        try:
            _job = inspection_job.begin(context, key, source, session, args, _revision, _advance)
        except Exception as exc:
            value = inspection_job.failure(key, session, exc)
            _publish(key, value)
            return value
        if _job:
            _job["revision"] = _revision  # Include the capture's dirty graph flush.
            return poll(key)
        return dict(job_id=key, status="busy", error="another_render_running")
    value = _start_worker(context, key, source, session, args)
    if value is not None:
        return value
    return _start_native(context, key, source, session, win, **args)


def _advance(job):
    global _job
    if _job is not job:
        return None
    value = inspection_job.advance(job, _document_window, _start_native)
    if value is None:
        return .1 if job["future"].done() else .01
    if _job is job:
        inspection_job.abandon(job)
        _job = None
        _publish(job["key"], value)
    return None


def _start_native(context, key, source, session, win, width=0, height=0, engine="", max_faces=0,
                  inspection=None, release_window=None, plan=None, prepared=None):
    """Invoke the interactive job on the private copy."""
    global _job
    reservation = prepared["reservation"] if prepared else render_slot.acquire("agent-preview:" + key)
    if reservation is None:
        return {"job_id": key, "status": "busy", "error": "another_render_running"}
    settings = []

    def set_value(owner, name, value):
        if inspection is None or scene is source:
            settings.append((owner, name, getattr(owner, name), value))
        elif name in {"device", "use_denoising"}:
            layer = prepared["view_layer"] if prepared else context.view_layer.name
            return inspection_job.set_render_pass(context, scene, layer, owner, name, value)
        setattr(owner, name, value)

    job = {"key": key, "scene": source, "settings": settings, "started_at": time.monotonic(),
           "revision": _revision, "finishing": False, "scene_session": session, "render": {},
           "reservation": reservation, "render_scene": None}
    if prepared:
        job.update(prepared_at=prepared["started_at"], plan=plan,
                   downgrade=prepared["downgrade"])
    _job = job
    scene = source
    try:
        if inspection is not None or render_scene.isolate_final(source):
            scene = render_scene.create(source, inspection=inspection is not None)
            if scene is not source:
                job["scene"] = job["render_scene"] = scene
                if prepared:
                    inspection_job.restore_frame(scene, prepared)
        job["render"] = _configure(context, source, scene, set_value, job, width, height,
                                   engine, max_faces, inspection)
        bpy.app.handlers.render_complete.append(_complete)
        bpy.app.handlers.render_cancel.append(_cancelled)
        if inspection is None:
            bpy.context.view_layer.update()
        kwargs, override = {}, {"window": win, "scene": source}
        if not prepared:
            if scene is not source:
                kwargs["scene"] = scene.name
                if scene.render.use_single_layer:
                    layer = scene.view_layers.get(getattr(win.view_layer, "name", ""))
                    kwargs["layer"] = (layer or scene.view_layers[0]).name
            release = release_window if release_window is not None else _release_route_pin
            if release(source, scene):
                override = {"window": win}
        view = context.preferences.view
        display = view.render_display_type
        try:
            view.render_display_type = "NONE"
            # WM_jobs_has_running includes suspended jobs. Start the grace period at invoke.
            job["started_at"] = time.monotonic()
            if prepared:
                ret = inspection_job.invoke(bpy, win, scene, prepared["view_layer"])
            else:
                with bpy.context.temp_override(**override):
                    ret = bpy.ops.render.render("INVOKE_DEFAULT", write_still=False, **kwargs)
        finally:
            view.render_display_type = display
        if "RUNNING_MODAL" not in ret:
            raise RuntimeError("async_render_not_started")
        render_slot.phase(reservation, "rendering")
        job["revision"] = prepared["revision"] if prepared else _revision
        return {"job_id": key, "status": "running", "render_revision": _revision,
                "scene_session": session, "render": dict(job["render"])}
    except Exception as exc:
        # A failure AFTER native invocation must not free the live renderer.
        if bpy.app.is_job_running("RENDER"):
            job["finishing"] = True
            bpy.app.timers.register(lambda: _finish(key, False), first_interval=0.1)
            return {"job_id": key, "status": "running", "scene_session": session,
                    "render": dict(job["render"])}
        _remove_render_handlers()
        try:
            _restore(job)
        finally:
            _job = None
            render_slot.release(reservation)
        value = (inspection_job.failure(key, session, exc) if inspection is not None else
                 dict(job_id=key, status="failed", error="async_render_unavailable", scene_session=session))
        value["render"] = job["render"] or _render_info(source)
        _publish(key, value)
        return value


_last_worker = {}   # diagnostics of the last worker job (QA and logs)


def last_worker_job() -> dict:
    return dict(_last_worker)


def _start_worker(context, key, source, session, args):
    global _job
    job = preview_worker.submit(context, key, source, session, args, lambda: _revision,
                                _flush_view_layer, _jobs_dir, _last_worker)
    if job is not None:
        _job = job
        return {"job_id": key, "status": "running", "render_revision": _revision,
                "scene_session": session, "render": dict(job["render"])}
    return None


def _poll_worker(job):
    global _job
    from mixar.modules.common.render_worker import supervisor

    key = job["key"]
    state = supervisor.poll(job["worker"])
    if state["state"] in ("queued", "running"):
        return {"job_id": key, "status": "running", "render_revision": job["revision"],
                "scene_session": job["scene_session"], "render": dict(job["render"])}
    _job = None

    def fallback(current):
        return preview_worker.fallback_native(current, bpy, _document_window, _start_native, _render_info)
    return preview_worker.finish(job, state, _last_worker, lambda: _revision, fallback, _publish)


def _flush_view_layer():
    """Include restore or snapshot writes in the next revision baseline."""
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass


def _document_window():
    """The document's main window: never the chat island or pill, which live
    in temporary companion windows (``queue_download._document_window``)."""
    windows = [w for w in bpy.context.window_manager.windows
               if getattr(w, "screen", None) is not None and not w.screen.is_temporary]
    return max(windows, key=lambda w: w.width * w.height) if windows else None
