# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Asynchronous agent previews. See docs/render-job-contract.md.

The worker renders a snapshot. Native fallback invokes the interactive job on
a private copy so a rendered viewport never follows our temporary engine.
Render callbacks run on the job thread and only schedule completion. The main
thread waits for teardown before reading pixels or restoring settings, and
settles the job before undo can free the scene. Keep any user changes.
Polling must not force evaluation. Viewport tags and shader writes advance
the revision. Render settings honor the user's device preference without
writing preferences or Lock Interface.
"""

import base64
import re
import tempfile
import time

import bpy
from bpy.app.handlers import persistent

from . import render_device, render_scene
from mixar.modules.common.render_coordinator import core as render_slot

from . import preview_settings, preview_worker
from .preview_settings import (
    MAX_EDGE_PX, FINAL_MAX_EDGE_PX, CYCLES_FINAL_SAMPLE_CAP, _apply_resolution,
    _render_info,
)
from .preview_worker import _jobs_dir, _drop_worker_job, _forget_worker_snapshots

RESULTS_NS = "mixie_agent_preview"
# Bound encoded results independently of dimensions: noisy frames can be much
# larger than typical previews. Base64 still fits under the 16 MiB WS limit.
MAX_PNG_BYTES = 8_000_000
# save_render runs on the UI thread after the native render job finishes.
# Use Blender's fast default: maximum compression can stall a large preview
# for seconds. Compression changes file size, never the decoded pixels.
PNG_COMPRESSION = 15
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
    # The render evaluates its own graph; only viewport changes invalidate it.
    if depsgraph.mode != "VIEWPORT":
        return
    # Even a truth test on updates searches the ID list for the first match.
    # An object/scene tag invalidates conservatively, including deleted IDs.
    tagged = getattr(depsgraph, "id_type_updated", None)
    if (tagged and (tagged("OBJECT") or tagged("SCENE"))) or depsgraph.updates:
        _revision += 1


def note_shader_write():
    """A private workspace shader can change without a viewport update."""
    global _revision
    _revision += 1


def _publish(key, value):
    _records[key] = value
    # Only a few bounded PNGs may remain in client memory.
    while len(_records) > MAX_RESULTS:
        del _records[next(iter(_records))]
    bpy.app.driver_namespace[RESULTS_NS] = _records


def _restore(job):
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
    # Flush our own writes so they are counted in the revision NOW, before the
    # baseline is taken — otherwise the restore itself reads as a scene change.
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass


def _remove_render_handlers():
    for handlers, callback in ((bpy.app.handlers.render_complete, _complete),
                               (bpy.app.handlers.render_cancel, _cancelled)):
        if callback in handlers:
            handlers.remove(callback)


def _read_png(scene) -> bytes:
    image = bpy.data.images.get("Render Result")
    # has_data is not a pixel check for the Render Result: it reports only an
    # acquired image buffer. A --background worker never acquires one, and since
    # Blender 5.3 neither does the UI process once the render job has ended
    # (has_data False, size [0, 0]) although the render holds its pixels.
    # save_render reads them; it failing or writing nothing is "no pixels".
    if image is None:
        raise RuntimeError("missing_pixels")
    with tempfile.TemporaryDirectory(prefix="mixar_preview_") as folder:
        path = folder + "/preview.png"
        settings = scene.render.image_settings
        fmt, compression = settings.file_format, settings.compression
        try:
            settings.file_format = "PNG"
            settings.compression = PNG_COMPRESSION
            try:
                image.save_render(path, scene=scene)
            except Exception as exc:
                # Blender's message names the image and the path; keep the code.
                raise RuntimeError("missing_pixels") from exc
        finally:
            settings.file_format = fmt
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
    render_slot.phase(job["reservation"], "finalizing")
    scene = job["scene"]
    result = {"job_id": key, "status": "lost" if lost else "cancelled",
              "render_revision": job["revision"], "scene_session": job["scene_session"]}
    try:
        if completed:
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
            result["render"] = dict(job["render"],
                                    elapsed_seconds=round(time.monotonic() - job["started_at"], 3))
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


@persistent
def _before_load(_unused, _extra=None):
    global _job, _revision
    if _job is not None:
        if _job.get("worker"):
            _drop_worker_job(_job)
        else:
            render_slot.release(_job["reservation"])
    _job = None
    _forget_worker_snapshots()
    _revision += 1
    _records.clear()
    _remove_render_handlers()


@persistent
def _sweep_render_scenes(*_args):
    """Undo, a checkpoint restore or a file saved mid-render can bring back a
    private render scene after its job ended: remove all but the live one."""
    try:
        render_scene.sweep(keep=_job.get('render_scene') if _job is not None else None)
    except Exception:
        pass


@persistent
def _before_undo(*_args):
    """Undo has already killed the job (``WM_jobs_kill_all``) and frees the data
    only after this handler: settle now, while the copy and rig are still valid.
    A later ``_finish`` would write through dangling references and crash."""
    if _job is not None and not _job.get("worker"):
        # A worker job renders its own snapshot: undo changes nothing it uses.
        _finish(_job["key"], _job.get("completed", False))


def _install():
    for handlers, callback in ((bpy.app.handlers.depsgraph_update_post, _changed),
                               (bpy.app.handlers.load_pre, _before_load),
                               (bpy.app.handlers.load_post, _sweep_render_scenes),
                               (bpy.app.handlers.undo_pre, _before_undo),
                               (bpy.app.handlers.redo_pre, _before_undo),
                               (bpy.app.handlers.undo_post, _sweep_render_scenes),
                               (bpy.app.handlers.redo_post, _sweep_render_scenes)):
        if callback not in handlers:
            handlers.append(callback)


def _release_route_pin(source, scene) -> bool:
    """Put a routed script's window back on the user's tab before the invoke.

    Left to the executor's restore after the script, that scene switch freed the
    job's RenderEngine mid-start (``main_thread_routing.release_pin``). Only for a
    job on the private copy, which the operator names itself, and only when the
    tab it returns to is on the source's frame: the render operator copies the
    CONTEXT scene's frame onto the scene it renders. Every other job keeps the
    old order and relies on the ``engine.cc`` overlay. True when released.
    """
    if scene is source:
        return False
    try:
        from . import main_thread_routing as routing
    except ImportError:
        return False
    target = routing.pin_restore_target()
    if target is None or target.frame_current != source.frame_current:
        return False
    return routing.release_pin("native_render")


def poll(key):
    """Read-only state delivery, including changes since render completion."""
    if _job is not None and _job["key"] == key and _job.get("worker"):
        running = _poll_worker(_job)
        if running is not None:
            return running
    elif _job is not None and _job["key"] == key:
        if (not _job["finishing"] and time.monotonic() - _job["started_at"] > LOST_AFTER_S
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
    """Start the preview job for ``key``; idempotent for a key already seen.

    ``width``/``height``/``engine`` are the backend's request (see
    ``_apply_settings``); a call that omits them keeps the old behaviour — the
    scene's own engine at the 768 px preview cap.

    ``max_faces`` is the backend's machine-derived geometry budget; a render
    whose CHOSEN engine is Cycles on a scene above it is downgraded to EEVEE and
    says so in ``render["engine_downgraded"]``.
    """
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
    value = _start_worker(context, key, source, session, args)
    if value is not None:
        return value
    return _start_native(context, key, source, session, win, **args)


def _start_native(context, key, source, session, win, width=0, height=0, engine="", max_faces=0,
                  inspection=None, release_window=None):
    """The in-process path: Blender's interactive render job on a private copy.

    ``release_window(source, scene)`` puts a pinned window back on the user's
    tab before the invoke (default: the routed script's pin,
    ``_release_route_pin``); True when it did."""
    global _job
    reservation = render_slot.acquire("agent-preview:" + key)
    if reservation is None:
        return {"job_id": key, "status": "busy", "error": "another_render_running"}
    settings = []

    def set_value(owner, name, value):
        settings.append((owner, name, getattr(owner, name), value))
        setattr(owner, name, value)

    job = {"key": key, "scene": source, "settings": settings, "started_at": time.monotonic(),
           "revision": _revision, "finishing": False, "scene_session": session, "render": {},
           "reservation": reservation, "render_scene": None}
    _job = job
    scene = source
    try:
        if inspection is not None or render_scene.isolate_final(source):
            scene = render_scene.create(source, inspection=inspection is not None)
            job["scene"] = job["render_scene"] = scene
        job["render"] = _configure(context, source, scene, set_value, job, width, height,
                                   engine, max_faces, inspection)
        bpy.app.handlers.render_complete.append(_complete)
        bpy.app.handlers.render_cancel.append(_cancelled)
        kwargs = {}
        if scene is not source:
            # Name the copy through the operator, never the context: bpy.ops
            # first evaluates the context scene's viewport depsgraph, which for
            # the copy is a second full evaluation of the user's objects (and
            # crashed in base-flag evaluation). The context stays on the user's
            # scene, already evaluated. A single-layer render must name the
            # copy's own layer, or it takes the window's layer of the user's scene.
            kwargs["scene"] = scene.name
            if scene.render.use_single_layer:
                layer = scene.view_layers.get(getattr(win.view_layer, "name", ""))
                kwargs["layer"] = (layer or scene.view_layers[0]).name
        # Flush our own setting writes before taking the revision baseline, and
        # before the job thread exists: an evaluation after the invoke would run
        # beside the job's own depsgraph build over the same objects.
        bpy.context.view_layer.update()
        override = {"window": win, "scene": source}
        release = release_window if release_window is not None else _release_route_pin
        if release(source, scene):
            # The window now shows the user's tab, which the switch just
            # evaluated; it is the context, as for an unrouted script. bpy.ops
            # evaluates the context scene first, and the routed scene, shown by
            # no window any more, crashed that evaluation (deg copy-on-eval).
            override = {"window": win}
        # The pixels go to the agent; never open an image-editor window.
        view = context.preferences.view
        display = view.render_display_type
        try:
            view.render_display_type = "NONE"
            with bpy.context.temp_override(**override):
                ret = bpy.ops.render.render("INVOKE_DEFAULT", write_still=False, **kwargs)
        finally:
            view.render_display_type = display
        if "RUNNING_MODAL" not in ret:
            raise RuntimeError("async_render_not_started")
        render_slot.phase(reservation, "rendering")
        job["revision"] = _revision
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
        code = str(exc) if str(exc) in {
            'inspection_mode_unsupported', 'inspection_view_unsupported',
            'inspection_focus_not_found', 'inspection_mark_unavailable'} else 'async_render_unavailable'
        value = {"job_id": key, "status": "failed", "error": code,
                 "scene_session": session, "render": job["render"] or _render_info(source)}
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
    """Evaluate the tags the snapshot save left (its save handlers write scene
    properties), so the revision baseline taken next is not advanced by them."""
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
