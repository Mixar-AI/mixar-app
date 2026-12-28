# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Upload one build and put it online. Runs on its own thread; no ``bpy``.

Whatever happens, the publish ends in one terminal status, and an upload that
did not go live is discarded on the host. The game that was online before is
never touched by a failure: the host switches to the new files in one step.
"""

from __future__ import annotations

import os
import threading
from collections import deque
from dataclasses import dataclass

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_
from mixar.modules.web_publish.core.publish_state import format_message

from . import publish_state
from .publish_api import PublishApiError, UploadCancelled, put_file

_logger = get_logger(__name__)
PARALLEL_UPLOADS = 4
ATTEMPTS = 3
RETRY_SECONDS = 1.5
_UPLOAD_SHARE = 0.9  # of the progress bar; the rest is the host's copy

CANCELLED_TEXT = "The user cancelled the publish; nothing new is online."


@dataclass(frozen=True)
class Job:
    publish_id: str
    title: str
    share_id: str  # the game to replace, or ""
    folder: str  # a finished build folder: written once, never changed
    files: tuple  # ((name, bytes), ...)


def run(job: Job, service, store, *, put=put_file) -> None:
    created = None
    try:
        created = service.create(job.title, list(job.files), job.share_id)
        # An update's link is online already and stays the same.
        store.progress(job.publish_id, 0.02, created["url"])
        _upload(job, created["uploads"], store, put)
        if not store.begin_publishing(job.publish_id):
            raise UploadCancelled()
        record = _publish(service, created)
    except UploadCancelled:
        outcome = {"status": publish_state.CANCELLED, "error": CANCELLED_TEXT, "error_code": "cancelled"}
    except PublishApiError as exc:
        outcome = failure(exc.message, exc.params, exc.code)
    except Exception as exc:  # noqa: BLE001 - the thread must always report an end
        _logger.warning("game publish failed: %s", type(exc).__name__)
        outcome = failure(n_("The publish stopped because of an internal error ({kind})."),
                          {"kind": type(exc).__name__}, "internal_error")
    else:
        store.finish(job.publish_id, publish_state.READY, record=record)
        return
    # Told first: the host drops an abandoned upload by itself after a while.
    store.finish(job.publish_id, **outcome)
    if created is not None:
        try:
            service.discard(created["share_id"], created["revision"])
        except Exception as exc:  # noqa: BLE001
            _logger.info("an unpublished upload was left for the host to clean up: %s", type(exc).__name__)


def failure(template: str, args: dict | None, code: str) -> dict:
    """``PublishStore.finish`` arguments: English for the agent, the template
    for the toast, which translates it."""
    return {"status": publish_state.FAILED, "error": format_message(template, args), "error_code": code,
            "toast": (template, dict(args or {}))}


def _transient(exc: PublishApiError) -> bool:
    return exc.code == "network" or exc.status_code >= 500 or exc.status_code == 408


def _publish(service, created: dict) -> dict:
    """Asking twice is safe: the host answers the same for the same revision."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return service.publish(created["share_id"], created["revision"])
        except PublishApiError as exc:
            if attempt == ATTEMPTS or not _transient(exc):
                raise
        threading.Event().wait(RETRY_SECONDS * attempt)


def _upload(job: Job, uploads: dict, store, put) -> None:
    """Every file, a few at a time, the largest first."""
    total = sum(size for _name, size in job.files) or 1
    waiting = deque(sorted(job.files, key=lambda item: -item[1]))
    sent: dict = {}
    failures: list = []
    stop = threading.Event()

    def stopped() -> bool:
        return stop.is_set() or store.cancel_requested(job.publish_id)

    def one(name: str, size: int) -> None:
        def progress(done: int, _size: int) -> None:
            sent[name] = done
            store.progress(job.publish_id, 0.02 + (_UPLOAD_SHARE - 0.02) * sum(list(sent.values())) / total)

        url, headers = uploads[name]
        for attempt in range(1, ATTEMPTS + 1):
            try:
                put(url, headers, os.path.join(job.folder, name), size, progress, stopped)
                return
            except PublishApiError as exc:
                if attempt == ATTEMPTS or not _transient(exc):
                    raise
            if stop.wait(RETRY_SECONDS * attempt) or stopped():
                raise UploadCancelled()

    def pull() -> None:
        while not stopped():
            try:
                name, size = waiting.popleft()
            except IndexError:
                return
            try:
                one(name, size)
            except BaseException as exc:  # noqa: BLE001 - handed to the publish thread below
                failures.append(exc)
                stop.set()
                return

    # Daemon threads, not a pool: a pool's threads are joined when the app quits.
    helpers = []
    for index in range(min(PARALLEL_UPLOADS, len(job.files)) - 1):
        helper = threading.Thread(target=pull, daemon=True, name=f"mixar-game-upload-{index}")
        try:
            helper.start()
        except RuntimeError:
            break  # no more threads: this one does the work
        helpers.append(helper)
    pull()
    for helper in helpers:
        helper.join()
    if failures:
        # The first is the cause; the others were only told to stop.
        raise failures[0]
    if store.cancel_requested(job.publish_id):
        raise UploadCancelled()
