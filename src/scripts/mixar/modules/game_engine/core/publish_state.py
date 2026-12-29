# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""One publish from the agent's request to its end, behind one lock.

The approval, the upload thread, the timer and the agent's status call all
meet here and nowhere else. No ``bpy``. A finished publish stays readable by
its id for the session, so an agent that polls late still gets the outcome.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field, replace

AWAITING = "awaiting_user_approval"
UPLOADING = "uploading"
PUBLISHING = "publishing"
READY = "ready"
FAILED = "failed"
CANCELLED = "cancelled"
EXPIRED = "expired"
RUNNING = (UPLOADING, PUBLISHING)
TERMINAL = (READY, FAILED, CANCELLED, EXPIRED)

APPROVAL_SECONDS = 10 * 60
KEEP_PUBLISHES = 16
# The host cuts a longer title: the user approves exactly what goes online.
TITLE_LIMIT = 80


@dataclass(frozen=True)
class Publish:
    """A snapshot; the store swaps it for a new one on every change."""

    publish_id: str
    title: str
    scene_key: object  # which scene of this session it is about
    generation: int  # which opened file that scene belongs to
    share_id: str = ""  # the caller's own game this one replaces, or ""
    status: str = AWAITING
    progress: float = 0.0
    url: str = ""
    error: str = ""  # English, for the agent
    error_code: str = ""
    toast: tuple = ("", {})  # the same failure as (untranslated template, args)
    record: dict = field(default_factory=dict)  # {share_id, slug, url} once live
    deadline: float = 0.0
    announced: bool = False  # the outcome reached the scene and the user
    game: str = ""  # which game the user was asked about (build.mark), to notice a change

    @property
    def running(self) -> bool:
        return self.status in RUNNING

    @property
    def finished(self) -> bool:
        return self.status in TERMINAL


class PublishStore:
    def __init__(self, clock=time.monotonic):
        self._lock = threading.Lock()
        self._clock = clock
        self._items: dict = {}  # publish_id -> Publish, oldest first
        self._cancel: set = set()

    def _put(self, item: Publish, **changes) -> Publish:
        item = replace(item, **changes)
        self._items[item.publish_id] = item
        return item

    def _read(self, publish_id) -> Publish | None:
        item = self._items.get(publish_id)
        if item is not None and item.status == AWAITING and self._clock() >= item.deadline:
            item = self._put(item, status=EXPIRED, announced=True, error_code="expired", error=(
                "The user did not answer within 10 minutes; nothing was published."))
        return item

    def request(self, title: str, scene_key, generation: int, share_id: str = "", game: str = "") -> Publish | None:
        """A new publish that waits for the user; None while another one is
        uploading. An older request still waiting is replaced: there is one
        question on screen, and it is the latest."""
        with self._lock:
            waiting = None
            for publish_id in list(self._items):
                item = self._read(publish_id)
                if item.running:
                    return None
                waiting = item if item.status == AWAITING else waiting
            if waiting is not None:
                self._put(waiting, status=CANCELLED, announced=True, error_code="replaced",
                          error="A newer publish request replaced this one.")
            item = self._put(Publish("pub_" + secrets.token_hex(8), title, scene_key, generation, share_id),
                             deadline=self._clock() + APPROVAL_SECONDS, game=game)
            for publish_id in list(self._items)[:-KEEP_PUBLISHES]:
                del self._items[publish_id]
            return item

    def get(self, publish_id) -> Publish | None:
        with self._lock:
            return self._read(publish_id)

    def latest(self) -> Publish | None:
        with self._lock:
            return self._read(next(reversed(self._items), None))

    def waiting(self) -> Publish | None:
        item = self.latest()  # an older one was replaced when this was asked
        return item if item is not None and item.status == AWAITING else None

    def running(self) -> Publish | None:
        item = self.latest()
        return item if item is not None and item.running else None

    def approve(self, publish_id) -> Publish | None:
        """Take a waiting request, once. The guard on WHO may is ``approvals``."""
        with self._lock:
            item = self._read(publish_id)
            if item is None or item.status != AWAITING:
                return None
            return self._put(item, status=UPLOADING)

    def progress(self, publish_id, value: float, url: str = "") -> None:
        with self._lock:
            item = self._items.get(publish_id)
            if item is not None and item.running:
                self._put(item, progress=max(item.progress, min(float(value), 0.99)), url=url or item.url)

    def begin_publishing(self, publish_id) -> bool:
        """The last moment a cancel counts: False when one came first, and no
        later cancel is accepted. The host may flip the game live from here on."""
        with self._lock:
            item = self._items.get(publish_id)
            if item is None or item.status != UPLOADING or publish_id in self._cancel:
                return False
            self._put(item, status=PUBLISHING)
            return True

    def cancel(self, publish_id, error: str, code: str = "cancelled") -> bool:
        """Drop a waiting request, or tell a running upload to stop."""
        with self._lock:
            item = self._read(publish_id)
            if item is not None and item.status == AWAITING:
                self._put(item, status=CANCELLED, error=error, error_code=code, announced=True)
                return True
            if item is not None and item.status == UPLOADING:
                self._cancel.add(publish_id)
                return True
            return False

    def cancel_requested(self, publish_id) -> bool:
        with self._lock:
            return publish_id in self._cancel

    def finish(self, publish_id, status: str, *, error: str = "", error_code: str = "",
               toast: tuple = ("", {}), record: dict | None = None) -> None:
        with self._lock:
            item = self._items.get(publish_id)
            self._cancel.discard(publish_id)
            if item is None or item.finished:
                return
            record = dict(record or {})
            self._put(item, status=status, error=error, error_code=error_code, toast=toast, record=record,
                      url=record.get("url") or item.url, progress=1.0 if status == READY else item.progress)

    def take_outcome(self) -> Publish | None:
        """A finished publish nobody was told about yet, once."""
        with self._lock:
            for item in self._items.values():
                if item.finished and not item.announced:
                    return self._put(item, announced=True)
            return None


store = PublishStore()
