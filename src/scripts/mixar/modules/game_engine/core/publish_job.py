# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A publish on the main thread: the request, the hand-off to the upload
thread, and the outcome coming back.

A timer carries outcomes from the thread to the scene and the toast. The scene
is found by its session id, never as the active one, so a rename or another
scene tab cannot misfile a link; an outcome that lands after another file was
opened is dropped, because that file never asked for it.

Not for the agent: ``api_publish`` is its surface, and sandboxed scripts are
refused this module (``begin`` is what an approval unlocks).
"""

from __future__ import annotations

import functools
from contextlib import nullcontext

import bpy
from bpy.app.handlers import persistent

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_
from mixar.modules.web_publish.core.publish_state import format_message

from . import plain_reason, publish_worker
from . import publish_toasts as toasts
from .document import patch_document, stored_document
from .publish_state import APPROVAL_SECONDS, EXPIRED, READY, Publish, store
from .threads import start_daemon_thread

_logger = get_logger(__name__)
POLL_SECONDS = 0.5

# Bumped when another file is opened.
_generation = 0
# scene key -> its record as this session last left it (None: taken offline).
# An undo restores the scene as it was before, record included; see on_undo_redo.
_records: dict = {}
# The unpublish that is running or just ended: {scene_key, generation, done, error}.
_removal: dict = {}


class NotReady(Exception):
    """Nothing is wrong with the request; the user can press Publish again."""


# -- scenes --------------------------------------------------------------------


def scene_key(scene):
    """As ``build``: it survives a rename and an undo, and no two scenes share it."""
    return getattr(scene, "session_uid", None) or scene.name


def find_scene(key, generation: int):
    if generation != _generation:
        return None
    return next((scene for scene in bpy.data.scenes if scene_key(scene) == key), None)


def record_of(scene) -> dict:
    """``{share_id, slug, url}`` as the file has it. Untrusted: files travel."""
    record = stored_document(scene).get("publish")
    return record if isinstance(record, dict) else {}


def _write_record(scene, record: dict | None) -> None:
    patch_document(scene, {"publish": record})
    _records[scene_key(scene)] = record


# -- request and start ---------------------------------------------------------


def ask(title: str, scene, share_id: str) -> Publish | None:
    """Put the question to the user; None while another publish is uploading."""
    from . import build

    publish = store.request(title, scene_key(scene), _generation, share_id, build.mark(scene))
    if publish is None:
        return None
    ensure_handlers()
    toasts.ask(publish)
    bpy.app.timers.register(functools.partial(_expire, publish.publish_id),
                            first_interval=APPROVAL_SECONDS + 1, persistent=True)
    return publish


def _expire(publish_id: str) -> None:
    """The question leaves the screen when its time is up, unless a newer one is there."""
    publish = store.latest()
    if publish is not None and publish.publish_id == publish_id and publish.status == EXPIRED:
        toasts.dismiss()


def game_now(publish: Publish) -> str:
    """The game an approval would publish now: ``publish.game`` as long as it is
    the one the question was about. "" when its scene is gone."""
    from . import build

    scene = find_scene(publish.scene_key, publish.generation)
    return "" if scene is None else build.mark(scene)


def check_can_build(publish: Publish) -> None:
    """Before the approval is used up: a changed scene is exported again, which
    must not happen beside a render (it edits what the render thread reads)."""
    from mixar.modules.common.render_coordinator.core import busy

    from . import build

    scene = find_scene(publish.scene_key, publish.generation)
    if scene is None:
        return  # begin() reports it
    if not busy():
        return
    info = build.current(scene)
    # A scene no window shows is not evaluated while a render runs, so a move a
    # constraint or a parent makes there cannot be seen: "current" proves nothing.
    if info is None or info.stale(scene) or not _in_a_window(scene):
        raise NotReady(n_("Wait for the render to finish, then press Publish again."))


def _in_a_window(scene) -> bool:
    windows = getattr(bpy.context.window_manager, "windows", None) or ()
    return any(getattr(window, "scene", None) == scene for window in windows)


def begin(publish: Publish) -> bool:
    """Start the upload the user approved. False when it already failed; the
    outcome is reported either way."""
    from . import build

    try:
        scene = find_scene(publish.scene_key, publish.generation)
        if scene is None:
            return _fail(publish, n_("The scene of this game is no longer open."), {}, "scene_gone")
        with _in_scene(scene):
            info, result = build.ensure(scene)
        if info is None:
            return _fail_build(publish, scene, result)
        from .publish_api import GameShareService

        job = publish_worker.Job(publish.publish_id, publish.title, publish.share_id, info.folder,
                                 tuple((name, size) for name, size, *_sha in info.files))
        # Built here: an HTTPClient reads the configuration when it is made.
        service = GameShareService()
    except Exception as exc:  # noqa: BLE001 - an approved publish always gets an end
        _logger.warning("game publish did not start: %s", exc)
        return _fail(publish, n_("The publish stopped because of an internal error ({kind})."),
                     {"kind": type(exc).__name__}, "internal_error")
    if not start_daemon_thread(publish_worker.run, name="mixar-game-publish", args=(job, service, store)):
        return _fail(publish, n_("Mixar could not start the upload. Try again."), {}, "internal_error")
    toasts.uploading(publish)
    ensure_timer()
    return True


def _in_scene(scene):
    """The build reads the context's scene and view layer in places."""
    if scene == bpy.context.scene:
        return nullcontext()
    return bpy.context.temp_override(scene=scene)


def _fail(publish: Publish, template: str, args: dict, code: str) -> bool:
    store.finish(publish.publish_id, **publish_worker.failure(template, args, code))
    ensure_timer()
    return False


def _fail_build(publish: Publish, scene, result: dict) -> bool:
    """The agent reads the engine's exact reason; the user's toast has a plain one."""
    outcome = publish_worker.failure("{message}", {"message": result.get("error") or "The build failed."}, "build_failed")
    store.finish(publish.publish_id, **{**outcome, "toast": (plain_reason.why(scene, result), {})})
    ensure_timer()
    return False


def cancel_by_user() -> bool:
    """The toast's Cancel: drops the question, or stops the upload."""
    publish = store.waiting() or store.running()
    if publish is None or not store.cancel(publish.publish_id, "The user pressed Cancel; nothing was published."):
        return False
    toasts.dismiss()
    return True


# -- taking a game offline -------------------------------------------------------


def was_taken_offline(scene) -> bool:
    return _records.get(scene_key(scene), "") is None


def remove(scene, share_id: str) -> dict:
    """Start taking the scene's game offline: ``{done, error, error_code}``.
    Asked again, it answers how the last request went; a failure is told once,
    and asking after that tries again. One request at a time."""
    from .publish_api import GameShareService

    key, last = scene_key(scene), dict(_removal)
    if last and not last["done"]:
        return last
    _removal.clear()
    if last and last["error"] and (last["scene_key"], last["generation"]) == (key, _generation):
        return last
    ensure_handlers()
    _removal.update(scene_key=key, generation=_generation, done=False, error="", error_code="")
    if start_daemon_thread(_remove, name="mixar-game-unpublish", args=(dict(_removal), share_id, GameShareService())):
        ensure_timer()
        return dict(_removal)
    _removal.clear()
    return {"done": True, "error": "Mixar could not start the request. Try again.", "error_code": "internal_error"}


_removed: list = []  # one finished removal, from its thread to the timer


def _remove(removal: dict, share_id: str, service) -> None:
    from .publish_api import PublishApiError

    try:
        service.remove(share_id)
    except PublishApiError as exc:
        if exc.code != "not_found":  # already gone: the record goes too
            removal.update(error=format_message(exc.message, exc.params), error_code=exc.code)
    except Exception as exc:  # noqa: BLE001
        _logger.warning("game unpublish failed: %s", type(exc).__name__)
        removal.update(error=f"The request failed ({type(exc).__name__}).", error_code="internal_error")
    _removed.append(removal)


def _apply_removal() -> None:
    while _removed:
        removal = _removed.pop()
        _removal.update(done=True, error=removal["error"], error_code=removal["error_code"])
        scene = find_scene(removal["scene_key"], removal["generation"])
        if removal["error"] or scene is None:
            continue
        _write_record(scene, None)
        toasts.offline()


# -- the timer ---------------------------------------------------------------


def _mirror():
    # Asked first: a publish that ends right after is then taken by the next tick.
    active = store.running() is not None or bool(_removal and not _removal["done"])
    try:
        _apply_removal()
        while (publish := store.take_outcome()) is not None:
            _apply(publish)
    except Exception as exc:  # noqa: BLE001 - raising would end the timer for good
        _logger.warning("game publish outcome not applied: %s", exc)
    return POLL_SECONDS if active else None


def _apply(publish: Publish) -> None:
    toasts.outcome(publish)
    if publish.status != READY:
        return
    scene = find_scene(publish.scene_key, publish.generation)
    if scene is None:
        _logger.info("game publish outcome not stored: its scene is no longer open")
        return
    _write_record(scene, publish.record)


def ensure_timer() -> None:
    if not bpy.app.timers.is_registered(_mirror):
        bpy.app.timers.register(_mirror, first_interval=POLL_SECONDS, persistent=True)


# -- file and undo handlers ------------------------------------------------------


@persistent
def on_load_pre(*_args) -> None:
    global _generation
    _generation += 1
    _records.clear()
    publish = store.waiting()
    if publish is not None:
        store.cancel(publish.publish_id, "Another file was opened; nothing was published.", "file_closed")
        toasts.dismiss()


@persistent
def on_undo_redo(*_args) -> None:
    """Keep each scene's record on what is really online: an undo or a redo
    across the publish would lose the link, or bring a removed one back."""
    for key, record in list(_records.items()):
        try:
            scene = find_scene(key, _generation)
            if scene is not None and record_of(scene) != (record or {}):
                patch_document(scene, {"publish": record})
        except Exception as exc:  # noqa: BLE001 - a handler must never raise
            _logger.warning("game publish record not kept over an undo: %s", exc)


def ensure_handlers() -> None:
    """Idempotent; matched by module and name, so a reload never doubles one."""
    for slot, function in (("load_pre", on_load_pre), ("undo_post", on_undo_redo), ("redo_post", on_undo_redo)):
        handlers = getattr(bpy.app.handlers, slot)
        for existing in list(handlers):
            if (getattr(existing, "__module__", None), getattr(existing, "__name__", None)) == (
                    function.__module__, function.__name__):
                handlers.remove(existing)
        handlers.append(function)
