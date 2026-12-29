# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Another scene file (.mixar / .blend) as a reference, read in a worker.

The agent never appends or opens a whole scene from another file: every mesh,
material and packed image would stay in the user's file. Instead the backend
sends ``context_folder.inspect_scene`` / ``view_scene`` / ``query_scene`` RPCs
(``rpc.handle_request`` routes them here). Each checks the session's grant like
every other folder RPC and hands the file to the background Mixar worker
(``common/render_worker``, job kind ``reference``), which opens the REFERENCE
itself, read-only, and runs one op:

- ``inspect``: a bounded JSON summary (scenes, collections, objects, materials,
  node groups, images, worlds, cameras, the datablock names one may import);
- ``view``: a small render from a named camera, framing a named object or
  collection, or from the scene's own camera;
- ``query``: an agent script under the agent sandbox and time limit; whatever
  it changes is thrown away with the worker's document (each job reopens the
  file, so nothing carries over to the next).

The checks run on the RPC's thread; the worker pool is main-thread state, so
the job is queued from a timer and a 0.25 s main-thread poller answers the
request when it ends. The main thread never waits for the worker, and no
script lane is held. A worker crash costs one retry on a fresh worker, then a
fixed code (``reference_out_of_memory`` when the worker died of a failed
allocation, ``reference_worker_crashed`` otherwise). Replies carry no absolute path. Then
``importer.import_folder_file(..., names=[...])`` appends only what was named.
"""

import json
import os
import time
import uuid

from ..constants import (
    KIND_SCENE,
    MAX_QUERY_SCRIPT_CHARS,
    REFERENCE_JOB_TIMEOUT_S,
    REFERENCE_REPLY_MAX_S,
    RPC_INSPECT_SCENE,
    RPC_QUERY_SCENE,
    RPC_VIEW_SCENE,
)
from . import grants
from .errors import ContextFolderError, public_error
from .file_set import local_roots
from .paths import existing_file, file_kind, normalize_relative_path
from .registry import get_registry

KEY_PREFIX = "ref-"
#: The request is answered by then at the latest (inside the backend's 240 s wait).
WORKER_REPLY_MAX_S = REFERENCE_REPLY_MAX_S
_jobs = {}   # key -> {"worker", "roots", "started"} (main thread)

_WORKER_ERRORS = {
    "worker_crashed": ("reference_worker_crashed", "The scene file crashed the background reader twice; "
                       "the user's scene is unaffected"),
    "worker_timeout": ("reference_timeout", "Reading the scene file took too long and was stopped"),
    "worker_unavailable": ("reference_unavailable", "The background reader could not start"),
}
#: ``worker_crashed`` after the allocator failed (``supervisor.poll``'s ``out_of_memory``).
_OUT_OF_MEMORY = ("reference_out_of_memory", "This computer ran out of free memory while the background "
                  "reader had the scene file open, twice. Closing other scenes, Mixar windows or apps "
                  "frees memory; the user's scene is unaffected")


def _scene_file(session_id: str, folder_id: str, path: str):
    if not grants.is_granted(session_id, folder_id):
        raise ContextFolderError("folder_not_attached", "That folder is not attached to this chat")
    root = get_registry().resolve(folder_id)
    relative = normalize_relative_path(path)
    filepath = existing_file(root, relative)
    if file_kind(relative) != KIND_SCENE:
        raise ContextFolderError("not_scene", "Only .mixar and .blend scene files can be read this way")
    return root, filepath


def _local_forms(root, filepath, worker_root: str) -> list:
    """Every local prefix a worker reply could carry, longest first."""
    forms = set()
    for local in [*local_roots(root), os.path.dirname(str(filepath)), worker_root]:
        if not local:
            continue
        for form in (local, os.path.realpath(local)):
            forms.update({form, form.replace("/", "\\")})
    return sorted(forms, key=len, reverse=True)


def _redact(value, forms: list, home: str):
    """``value`` with every local prefix removed and the home folder as ``~``."""
    if isinstance(value, str):
        for form in forms:
            value = value.replace(form + os.sep, "").replace(form + "/", "").replace(form, "")
        return value.replace(home, "~") if home and len(home) > 1 else value
    if isinstance(value, list):
        return [_redact(item, forms, home) for item in value]
    if isinstance(value, dict):
        return {key: _redact(item, forms, home) for key, item in value.items()}
    return value


def submit(session_id: str, folder_id: str, path: str, op: str, params=None) -> str:
    """Queue ``op`` on the scene file for the reference worker; its key.
    Main thread (the worker pool's state)."""
    from mixar.modules.common.render_worker import supervisor

    root, filepath = _scene_file(session_id, folder_id, path)
    if not supervisor.available():
        raise ContextFolderError("reference_unavailable", "The background reader is not available in this session")
    key = KEY_PREFIX + uuid.uuid4().hex
    worker_root = supervisor.root_dir()
    out = os.path.join(worker_root, "jobs", "reference-%s.json" % key)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    job_id = supervisor.submit("reference", {
        "kind": "reference", "snapshot": str(filepath), "images": "", "scene": "", "view_layer": "",
        "params": dict(params or {}, op=op), "out": out}, timeout_s=REFERENCE_JOB_TIMEOUT_S)
    _jobs[key] = {"worker": job_id, "roots": _local_forms(root, filepath, worker_root),
                  "started": time.perf_counter()}
    return key


def _failure(code: str, message: str) -> dict:
    return {"success": False, "error": {"code": code, "message": message}}


def poll_job(key) -> dict:
    """``{"status": "running"}`` or ``{"status": "done", "result": reply}``,
    the RPC reply (``success`` always set). Main thread."""
    from mixar.modules.common.render_worker import supervisor

    job = _jobs.get(key)
    if job is None:
        return {"status": "done", "result": _failure("reference_job_unknown", "That read is no longer running")}
    state = supervisor.poll(job["worker"])
    if state["state"] in ("queued", "running"):
        return {"status": "running"}
    _jobs.pop(key, None)
    supervisor.forget(job["worker"])
    if state["state"] != "done":
        code, message = _WORKER_ERRORS.get(state.get("error"), (
            "reference_failed", "The background reader could not read this file"))
        if state.get("error") == "worker_crashed" and state.get("out_of_memory"):
            code, message = _OUT_OF_MEMORY
        return {"status": "done", "result": _failure(code, message)}
    try:
        with open(state["out"], encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        payload = None
    try:
        os.remove(state["out"])
    except OSError:
        pass
    if not isinstance(payload, dict):
        return {"status": "done", "result": _failure("reference_failed", "The background reader returned nothing")}
    payload["seconds"] = round(time.perf_counter() - job["started"], 2)
    return {"status": "done", "result": _redact(payload, job["roots"], os.path.expanduser("~"))}


def cancel_job(key) -> None:
    from mixar.modules.common.render_worker import supervisor

    job = _jobs.pop(key, None)
    if job is not None:
        supervisor.cancel(job["worker"])
        supervisor.forget(job["worker"])


POLL_INTERVAL_S = 0.25
_OPS = {RPC_INSPECT_SCENE: "inspect", RPC_VIEW_SCENE: "view", RPC_QUERY_SCENE: "query"}


def _op_params(op: str, params: dict) -> dict:
    """The worker's params for ``op``, or a refusal."""
    if op == "view":
        camera, target = str(params.get("camera") or ""), str(params.get("target") or "")
        if camera and target:
            raise ContextFolderError("invalid_view", "Pass a camera or a target, not both")
        return {"camera": camera, "target": target}
    if op == "query":
        script = params.get("script")
        if not isinstance(script, str) or not script.strip() or len(script) > MAX_QUERY_SCRIPT_CHARS:
            raise ContextFolderError("invalid_script", f"Pass a script of 1-{MAX_QUERY_SCRIPT_CHARS} characters")
        return {"script": script}
    return {}


def _on_main_thread(fn) -> None:
    import threading

    if threading.current_thread() is threading.main_thread():
        fn()
        return
    from mixar.modules.space_mixie_chat.core.main_thread_executor import run_on_main_thread
    if not run_on_main_thread(fn):
        raise ContextFolderError("reference_unavailable", "The background reader is not available right now")


def _start(session_id: str, folder_id: str, path: str, op: str, params: dict, respond) -> None:
    """Main thread: queue the job and poll it until ``respond`` gets its reply."""
    import bpy

    try:
        key = submit(session_id, folder_id, path, op, params)
    except Exception as exc:  # noqa: BLE001 — every failure becomes a path-free reply
        respond(public_error(exc))
        return
    deadline = time.monotonic() + WORKER_REPLY_MAX_S

    def _tick():
        try:
            state = poll_job(key)
        except Exception as exc:  # noqa: BLE001
            cancel_job(key)
            respond(public_error(exc))
            return None
        if state["status"] == "running":
            if time.monotonic() < deadline:
                return POLL_INTERVAL_S
            cancel_job(key)
            respond(_failure("reference_timeout", _WORKER_ERRORS["worker_timeout"][1]))
            return None
        respond(state["result"])
        return None

    bpy.app.timers.register(_tick, first_interval=POLL_INTERVAL_S)


def handle_rpc(method: str, params: dict, respond) -> None:
    """``context_folder.inspect_scene`` / ``view_scene`` / ``query_scene``:
    refusals answer at once; a read answers when its worker job ends."""
    params = params if isinstance(params, dict) else {}
    try:
        op = _OPS[method]
        session_id, folder_id = str(params.get("session_id") or ""), str(params.get("folder_id") or "")
        path = params.get("path")
        op_params = _op_params(op, params)
        _scene_file(session_id, folder_id, path)  # grant, path and kind, before the main thread
        _on_main_thread(lambda: _start(session_id, folder_id, path, op, op_params, respond))
    except Exception as exc:  # noqa: BLE001 — every failure becomes a path-free reply
        respond(public_error(exc))
