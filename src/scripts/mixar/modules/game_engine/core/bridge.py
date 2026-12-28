# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The playtest bridge's hub: commands to a running game page, and its replies.

A page (``game_runtime/src/dev``) says ``hello``, then long-polls for one
command at a time and posts one reply per command. Python worker threads call
``send`` and block until the reply. Thread-safe, no ``bpy``, and bounded: the
commands are a fixed list and none of them evaluates code.
"""

from __future__ import annotations

import itertools
import re
import threading
import time
from collections import deque
from typing import Any, Callable, Dict, List, Optional

#: Everything a page can be asked to do (docs/modules/game-engine.md, section 7).
COMMANDS = frozenset({"status", "start", "input", "run", "wait", "screenshot", "reload"})
#: How long one poll is held before the page polls again.
POLL_SECONDS = 25.0
#: A page between two polls still counts as connected for this long.
GRACE_SECONDS = 8.0
MAX_SESSIONS = 16
MAX_QUEUED = 32
MAX_ERRORS = 20

_SESSION = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_WAKE_SECONDS = 0.25  # how often a blocked ``send`` looks at its cancel event


class BridgeError(Exception):
    """A command that got no good answer. ``code``: closed, cancelled,
    no_session, busy, timeout, reloaded, command (the page refused it)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class PageGone(Exception):
    """The polling page must stop: another page took its session, or the hub closed."""


class UnknownSession(Exception):
    """The polling page must say hello (again) first."""


class _Command:
    __slots__ = ("id", "cmd", "args", "done", "ok", "value")

    def __init__(self, ident: int, cmd: str, args: Dict[str, Any]):
        self.id = ident
        self.cmd = cmd
        self.args = args
        self.done = False
        self.ok = False
        self.value: Any = None

    def wire(self) -> Dict[str, Any]:
        return {"id": self.id, "cmd": self.cmd, "args": self.args}

    def finish(self, ok: bool, value: Any) -> None:
        self.done, self.ok, self.value = True, ok, value


class _Session:
    def __init__(self, ident: str):
        self.id = ident
        self.page = ""
        self.pages = 0          # how many pages have said hello under this id
        self.order = 0          # rises with every new page: the newest wins
        self.engine = self.backend = self.state = ""
        self.errors: List[Dict[str, Any]] = []
        self.queue: deque = deque()
        self.inflight: Optional[_Command] = None
        self.poll_seq = 0
        self.polling = False
        self.last_seen = 0.0


def valid_session(value: Any) -> bool:
    return isinstance(value, str) and bool(_SESSION.match(value))


def clean_errors(raw: Any) -> List[Dict[str, Any]]:
    """The page's error list, bounded and typed: it ends up in front of the agent."""
    out = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        item: Dict[str, Any] = {"message": str(entry.get("message") or "")[:400],
                                "where": str(entry.get("where") or "")[:120]}
        if entry.get("stack"):
            item["stack"] = str(entry["stack"])[:600]
        if isinstance(entry.get("at"), (int, float)):
            item["at"] = entry["at"]
        out.append(item)
        if len(out) >= MAX_ERRORS:
            break
    return out


class BridgeHub:
    """Sessions and their commands. One lock; every wait is on one condition."""

    def __init__(self, poll_seconds: float = POLL_SECONDS, grace_seconds: float = GRACE_SECONDS):
        self.poll_seconds = poll_seconds
        self.grace_seconds = grace_seconds
        self._cond = threading.Condition()
        self._sessions: Dict[str, _Session] = {}
        self._ids = itertools.count(1)
        self._order = itertools.count(1)
        self._closed = False

    # --- The page's side (HTTP handler threads)
    def hello(self, payload: Dict[str, Any]) -> None:
        """Register a page, or refresh what it says about itself.

        ``page`` is a nonce the page makes once. A different one means the
        page was reloaded or opened again: whatever the old one was doing
        failed, and its poll must not swallow the next command.
        """
        ident = payload.get("session")
        if not valid_session(ident):
            raise ValueError("Bad session")
        page = str(payload.get("page") or "")[:64]
        with self._cond:
            if self._closed:
                raise PageGone()
            session = self._sessions.get(ident)
            if session is None:
                self._make_room()
                session = self._sessions[ident] = _Session(ident)
            if session.pages == 0 or not page or page != session.page:
                session.page = page
                session.pages += 1
                session.order = next(self._order)
                session.poll_seq += 1  # the old page's held poll returns empty
                session.polling = False
                if session.inflight is not None:
                    session.inflight.finish(False, BridgeError(
                        "reloaded", "The page reloaded before it answered"))
                    session.inflight = None
            session.engine = str(payload.get("engine") or "")[:40]
            self._describe(session, payload)
            self._cond.notify_all()

    def poll(self, ident: str, page: str = "", timeout: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """The next command for this page, or None when there is none for now."""
        deadline = time.monotonic() + (self.poll_seconds if timeout is None else timeout)
        with self._cond:
            session = self._sessions.get(ident)
            if self._closed:
                raise PageGone()
            if session is None:
                raise UnknownSession()
            if page and session.page and page != session.page:
                raise PageGone()
            session.poll_seq += 1
            mine = session.poll_seq
            session.polling = True
            session.last_seen = time.monotonic()
            self._cond.notify_all()  # an older poll of this page gives way
            try:
                # The page only polls when it is idle, so a command still
                # unanswered here was lost on the way: hand it over again.
                if session.inflight is not None:
                    return session.inflight.wire()
                while True:
                    if self._closed:
                        raise PageGone()
                    if session.poll_seq != mine:
                        return None
                    if session.queue:
                        session.inflight = session.queue.popleft()
                        return session.inflight.wire()
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return None
                    self._cond.wait(left)
            finally:
                if session.poll_seq == mine:
                    session.polling = False
                    session.last_seen = time.monotonic()

    def reply(self, payload: Dict[str, Any]) -> bool:
        """The answer to the command in flight. False for one nobody waits for."""
        with self._cond:
            session = self._sessions.get(payload.get("session") or "")
            if session is None:
                return False
            session.last_seen = time.monotonic()
            self._describe(session, payload)
            command = session.inflight
            if command is None or command.id != payload.get("id"):
                return False
            session.inflight = None
            if payload.get("ok"):
                command.finish(True, payload.get("result"))
            else:
                command.finish(False, BridgeError(
                    "command", str(payload.get("error") or "The game refused the command")[:600]))
            self._cond.notify_all()
            return True

    # --- Python's side (worker threads)
    def send(self, ident: Optional[str], cmd: str, args: Optional[Dict[str, Any]] = None,
             timeout: float = 30.0, cancel: Optional[threading.Event] = None) -> Any:
        """Run ``cmd`` in the page and return its result; raises ``BridgeError``.

        ``ident`` None means the newest connected page. Blocks: never call it
        on the main thread.
        """
        if cmd not in COMMANDS:
            raise BridgeError("command", f"There is no bridge command {cmd!r}")
        deadline = time.monotonic() + timeout
        with self._cond:
            session = self._sessions.get(ident) if ident else self._newest("")
            if session is None:
                raise BridgeError("no_session", "No game page is connected")
            if len(session.queue) >= MAX_QUEUED:
                raise BridgeError("busy", "Too many commands are waiting for the page")
            command = _Command(next(self._ids), cmd, dict(args or {}))
            session.queue.append(command)
            self._cond.notify_all()
            try:
                while not command.done:
                    self._stop_waiting(cancel)
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise BridgeError("timeout", f"The page did not answer '{cmd}' within {timeout:g} s")
                    self._cond.wait(min(left, _WAKE_SECONDS))
            finally:
                if not command.done:  # nobody waits for it any more
                    if session.inflight is command:
                        session.inflight = None
                    elif command in session.queue:
                        session.queue.remove(command)
        if not command.ok:
            raise command.value
        return command.value

    def wait_for(self, ident: str, test: Callable[[Dict[str, Any]], bool], timeout: float,
                 cancel: Optional[threading.Event] = None) -> Optional[Dict[str, Any]]:
        """Block until the session exists and ``test(info)`` holds; None on timeout."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                session = self._sessions.get(ident)
                info = self._info(session) if session is not None else None
                if info is not None and test(info):
                    return info
                self._stop_waiting(cancel)
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(min(left, _WAKE_SECONDS))

    def info(self, ident: str) -> Optional[Dict[str, Any]]:
        with self._cond:
            session = self._sessions.get(ident)
            return self._info(session) if session is not None else None

    def newest(self, prefix: str = "") -> Optional[str]:
        """The id of the newest connected page whose session starts with ``prefix``."""
        with self._cond:
            session = self._newest(prefix)
            return session.id if session is not None else None

    def forget(self, ident: str) -> None:
        with self._cond:
            session = self._sessions.pop(ident, None)
            if session is not None:
                self._drop(session, "The page was closed")

    def close(self) -> None:
        """End every poll and every ``send``, for good."""
        with self._cond:
            self._closed = True
            for session in self._sessions.values():
                session.poll_seq += 1
            self._cond.notify_all()

    # --- Internals (call with the lock held)
    def _describe(self, session: _Session, payload: Dict[str, Any]) -> None:
        for key in ("backend", "state"):
            if isinstance(payload.get(key), str):
                setattr(session, key, payload[key][:40])
        if "errors" in payload:
            session.errors = clean_errors(payload["errors"])
        session.last_seen = time.monotonic()

    def _info(self, session: _Session) -> Dict[str, Any]:
        return {"session": session.id, "pages": session.pages, "engine": session.engine,
                "backend": session.backend, "state": session.state,
                "errors": list(session.errors), "live": self._live(session)}

    def _live(self, session: _Session) -> bool:
        # A page busy with a long command neither polls nor says anything.
        return (session.polling or session.inflight is not None
                or time.monotonic() - session.last_seen < self.grace_seconds)

    def _newest(self, prefix: str) -> Optional[_Session]:
        live = [s for s in self._sessions.values() if s.id.startswith(prefix) and self._live(s)]
        return max(live, key=lambda s: s.order, default=None)

    def _make_room(self) -> None:
        while len(self._sessions) >= MAX_SESSIONS:
            oldest = min(self._sessions.values(), key=lambda s: (self._live(s), s.last_seen))
            del self._sessions[oldest.id]
            self._drop(oldest, "The page was replaced by newer ones")

    def _drop(self, session: _Session, why: str) -> None:
        session.poll_seq += 1
        for command in [session.inflight, *session.queue]:
            if command is not None:
                command.finish(False, BridgeError("no_session", why))
        session.inflight = None
        session.queue.clear()
        self._cond.notify_all()

    def _stop_waiting(self, cancel: Optional[threading.Event]) -> None:
        if self._closed:
            raise BridgeError("closed", "The preview was stopped")
        if cancel is not None and cancel.is_set():
            raise BridgeError("cancelled", "The playtest was cancelled")
