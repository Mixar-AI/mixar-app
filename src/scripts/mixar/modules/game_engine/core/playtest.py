# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Playtests: a build played in a browser by a worker thread, reported as facts.

``PlaytestRunner.begin`` returns an id at once. One worker at a time then opens
the build (a browser of our own nobody sees, else the user's preview tab),
waits for the game to be ready, plays the steps through the bridge, takes the
pictures and records the result, which the agent polls. No ``bpy`` here: what
needs the main thread (opening the user's browser) goes through ``open_tab``.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, NamedTuple, Optional

from mixar.config.logging_config import get_logger

from . import browser as browser_module
from .bridge import BridgeError
from .playtest_summary import summarise
from .playtest_words import clean_result, without_places

logger = get_logger(__name__)

STARTING, RUNNING, DONE, FAILED = "starting", "running", "done", "failed"
HEADLESS, TAB = "headless", "tab"
CANCELLED = "The playtest was cancelled"
MAX_KEPT = 12       # finished playtests an agent can still ask about
MAX_WAITING = 4
MAX_FRAMES = 8
FRAME_WIDTH = 640
MAX_FRAME_CHARS = 320 * 1024  # base64; the page keeps to 300 KB


class Limits(NamedTuple):
    """Seconds each stage may take before the playtest fails and says which."""

    hello: float = 45.0        # a browser of ours: start, load, first script
    hello_grace: float = 4.0   # still silent this long after its script failed: it is not coming
    tab_hello: float = 75.0    # the user's browser may have to start first
    ready: float = 120.0
    error_grace: float = 12.0  # still loading this long after an error: likewise
    run: float = 130.0         # above the page's own limit, which returns what it has
    screenshot: float = 60.0
    command: float = 20.0
    pulse: float = 1.0


class PlaytestFailure(Exception):
    """A playtest that cannot go on, in words for the agent."""


class _BrowserEnded(PlaytestFailure):
    """Our own browser did not start or did not stay; the user's may do better."""


class Playtest:
    """One playtest. The worker writes, the main thread reads, under one lock."""

    def __init__(self, folder: str, steps: List[Dict[str, Any]], capture: str, browser: str,
                 warnings: List[str], entity_defs: Dict[str, Any]):
        self.id = "pt_" + secrets.token_hex(6)
        self.folder = folder
        self.steps = steps
        self.capture = capture  # "", "end" or "steps"
        self.browser = browser
        self.entity_defs = entity_defs
        self.cancel = threading.Event()
        self.began = time.monotonic()
        self._lock = threading.Lock()
        self._status = STARTING
        self._stage = "waiting"
        self._error = ""
        self._result: Optional[Dict[str, Any]] = None
        self._frames: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self.warnings = list(warnings)

    @property
    def finished(self) -> bool:
        with self._lock:
            return self._status in (DONE, FAILED)

    def enter(self, stage: str, status: Optional[str] = None) -> None:
        with self._lock:
            self._stage = stage
            self._status = status or self._status

    def add_frame(self, name: str, shot: Dict[str, Any]) -> None:
        with self._lock:
            self._frames[name] = shot

    def finish(self, result: Dict[str, Any], error: str = "") -> None:
        """The one way words of a browser, a page or an exception reach the agent."""
        result["warnings"] = list(self.warnings)
        clean_result(result)
        error = without_places(error)
        with self._lock:
            result["frames"] = [{"name": name, "at": shot.get("at")} for name, shot in self._frames.items()]
            self._result, self._error = result, error
            self._status = FAILED if error else DONE

    def report(self) -> Dict[str, Any]:
        with self._lock:
            out: Dict[str, Any] = {"status": self._status, "result": self._result}
            if self._error:
                out["error"] = self._error
            if self._status in (STARTING, RUNNING):
                out["stage"] = self._stage
                out["seconds"] = round(time.monotonic() - self.began, 1)
            return out

    def frame(self, name: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._frames.get(name)


class _Stop:
    """What makes a wait on the page pointless: a cancel, or our browser gone."""

    def __init__(self, cancel: threading.Event):
        self.cancel = cancel
        self.browser = None

    def browser_ended(self) -> bool:
        return self.browser is not None and not self.browser.alive()

    def is_set(self) -> bool:
        return self.cancel.is_set() or self.browser_ended()


class _Page(NamedTuple):
    hub: Any
    session: str
    kind: str
    token: str      # the address it was served from
    stop: _Stop


class OwnBrowsers:
    """What a runner may do with browsers. It never holds the ``browser``
    module itself: an object that does hands out ``os`` and ``sys`` as well."""

    @staticmethod
    def find_browser():
        return browser_module.find_browser()

    @staticmethod
    def launch_headless(url: str, found):
        return browser_module.launch_headless(url, found)

    @staticmethod
    def stop(ours) -> None:
        browser_module.stop(ours)


class PlaytestRunner:
    """Keeps recent playtests and plays them one at a time.

    ``open_tab(url)`` asks the main thread to open the user's browser; it only
    asks, as it is called with the runner's lock held.
    ``browsers`` is a test's stand-in for ``OwnBrowsers``.
    """

    def __init__(self, server, open_tab: Optional[Callable[[str], None]],
                 browsers=None, limits: Limits = Limits()):
        self._server = server
        self._open_tab = open_tab
        self._browsers = browsers or OwnBrowsers()
        self._limits = limits
        self._lock = threading.Lock()
        self._turn = threading.Lock()
        self._tests: "OrderedDict[str, Playtest]" = OrderedDict()

    # --- Any thread
    def begin(self, folder: str, steps: List[Dict[str, Any]], capture: str = "end", browser: str = "auto",
              warnings: Optional[List[str]] = None, entity_defs: Optional[Dict[str, Any]] = None) -> Playtest:
        test = Playtest(folder, steps, capture, browser, warnings or [], entity_defs or {})
        with self._lock:
            waiting = [t for t in self._tests.values() if not t.finished]
            if len(waiting) >= MAX_WAITING:
                raise PlaytestFailure("Other playtests are still running; wait for one to finish")
            for old in [t.id for t in self._tests.values() if t.finished][:-(MAX_KEPT - 1)]:
                del self._tests[old]
            self._tests[test.id] = test
        threading.Thread(target=self._work, args=(test,), name="mixar-playtest", daemon=True).start()
        return test

    def get(self, ident: str) -> Optional[Playtest]:
        with self._lock:
            return self._tests.get(ident)

    def busy(self) -> bool:
        with self._lock:
            return any(not test.finished for test in self._tests.values())

    def cancel_all(self) -> int:
        """Under one lock with ``_go_ahead``: the first one cancelled gives up
        its turn, and the next must not take it before its own flag is set."""
        with self._lock:
            tests = [test for test in self._tests.values() if not test.finished]
            for test in tests:
                test.cancel.set()
        return len(tests)

    # --- The worker thread
    def _go_ahead(self, test: Playtest, open_tab: Optional[Callable[[], None]] = None) -> None:
        """Raise if ``test`` was cancelled; else ask for the user's tab, before a
        cancel can come between. Our own browser takes too long to start for
        that: a cancel in the meantime ends it at the first wait on its page."""
        with self._lock:
            if test.cancel.is_set():
                raise PlaytestFailure(CANCELLED)
            if open_tab is not None:
                open_tab()

    def _work(self, test: Playtest) -> None:
        runs: List[Dict[str, Any]] = []
        facts: Dict[str, Any] = {}
        error = ""
        while not self._turn.acquire(timeout=0.25):
            if test.cancel.is_set():
                test.finish({}, CANCELLED)
                return
        try:
            self._play(test, runs, facts)
        except (PlaytestFailure, BridgeError) as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001 - the agent must get an answer, not a stuck "running"
            logger.exception("playtest failed")
            error = f"The playtest itself failed ({exc.__class__.__name__})"
        finally:
            self._turn.release()
        try:
            result = _merge(test, runs, facts)
        except Exception:  # noqa: BLE001 - odd data from a page must not leave it "running"
            logger.exception("playtest result could not be read")
            result, error = {"summary": [], "errors": []}, error or "The page's answer made no sense"
        test.finish(result, error)

    def _play(self, test: Playtest, runs: List[Dict[str, Any]], facts: Dict[str, Any]) -> None:
        self._go_ahead(test)
        if self._server.hub is None:
            raise PlaytestFailure("The preview was stopped")
        opened: List[Any] = []  # browsers of ours to stop, addresses to take back
        page: Optional[_Page] = None
        try:
            page = self._open(test, opened, facts)
            facts["browser"] = page.kind
            self._until_ready(test, page)
            test.enter("playing", RUNNING)
            self._command(page, "start", {"hold": True}, self._limits.ready)
            self._steps(test, page, runs)
        except BridgeError as exc:
            if exc.code == "cancelled" and page is not None and page.stop.browser_ended():
                raise PlaytestFailure("The browser closed in the middle of the playtest") from exc
            raise
        finally:
            if page is not None:
                self._last_look(test, page, facts)
            for undo in reversed(opened):
                undo()

    # --- Opening the game
    def _open(self, test: Playtest, opened: List[Any], facts: Dict[str, Any]) -> _Page:
        test.enter("opening the game in a browser")
        if test.browser != TAB:
            found = self._browsers.find_browser()
            if found is not None:
                try:
                    return self._open_headless(test, found, opened, facts)
                except _BrowserEnded as exc:
                    if test.browser == HEADLESS or self._open_tab is None:
                        raise
                    test.warnings.append(f"{exc} The preview tab was used instead.")
            elif test.browser == HEADLESS or self._open_tab is None:
                raise PlaytestFailure("No Chrome, Edge, Chromium or Brave was found on this computer")
        if self._open_tab is None:
            raise PlaytestFailure("There is no browser window to play in here")
        return self._open_user_tab(test, facts)

    def _open_headless(self, test, found, opened, facts) -> _Page:
        hub = self._server.hub
        session = f"{HEADLESS}-{secrets.token_hex(6)}"
        handle = self._server.mount(test.folder)
        opened.append(lambda: self._server.unmount(handle.token))
        opened.append(lambda: hub.forget(session))
        self._go_ahead(test)
        try:
            ours = self._browsers.launch_headless(f"{handle.url}?mxbridge={session}", found)
        except OSError as exc:
            raise _BrowserEnded(f"{found.name} did not start ({exc.__class__.__name__}).") from exc
        opened.append(lambda: self._browsers.stop(ours))
        facts["browser_name"] = found.name
        page = _Page(hub, session, HEADLESS, handle.token, _Stop(test.cancel))
        page.stop.browser = ours
        try:
            silent = self._until_hello(page, ours)
        except BridgeError as exc:
            if exc.code == "cancelled" and page.stop.browser_ended() and not test.cancel.is_set():
                raise _BrowserEnded(f"{found.name} closed at once: {ours.last_words() or 'no reason given'}.") from exc
            raise
        if silent is not None:
            raise PlaytestFailure(self._no_hello(page, ours.console(), silent))
        return page

    def _until_hello(self, page: _Page, ours: Any) -> Optional[float]:
        """None once our page has reported in, or the seconds waited when it will not."""
        began = time.monotonic()
        failed_at: Optional[float] = None
        while True:
            if page.hub.wait_for(page.session, lambda _info: True, self._limits.pulse, page.stop) is not None:
                return None
            now = time.monotonic()
            if failed_at is None and self._cannot_start(page, ours):
                failed_at = now
            if now - began > self._limits.hello or (failed_at is not None and now - failed_at > self._limits.hello_grace):
                return now - began

    def _cannot_start(self, page: _Page, ours: Any) -> bool:
        """A script that threw or is not there before the engine could say hello."""
        _served, missing = self._server.requests(page.token)
        return any(name.endswith(".js") for name in missing) or any("Uncaught" in line for line in ours.console())

    def _open_user_tab(self, test: Playtest, facts: Dict[str, Any]) -> _Page:
        hub = self._server.hub
        current = self._server.current()
        if hub is None or current is None:
            raise PlaytestFailure("The preview was stopped")
        facts["browser_name"] = "the user's browser"
        session = hub.newest(TAB + "-")
        before = 0
        if session is not None:  # it may still show the build before this one
            test.enter("reloading the preview tab")
            before = (hub.info(session) or {}).get("pages", 0)
            hub.send(session, "reload", timeout=self._limits.command, cancel=test.cancel)
        else:
            test.enter("waiting for the user's browser")
            session = f"{TAB}-{secrets.token_hex(6)}"
            self._go_ahead(test, lambda: self._open_tab(f"{current.url}?mxbridge={session}"))
        page = _Page(hub, session, TAB, current.token, _Stop(test.cancel))
        if hub.wait_for(session, lambda info: info["pages"] > before, self._limits.tab_hello, page.stop) is None:
            raise PlaytestFailure(self._no_hello(page, [], self._limits.tab_hello))
        return page

    def _no_hello(self, page: _Page, console: List[str], seconds: float) -> str:
        served, missing = self._server.requests(page.token)
        text = f"The game's page did not report in within {seconds:.0f} s."
        if not served:
            text += " The browser never asked for it."
        elif "engine.js" not in served:
            text += f" It loaded {', '.join(served[:4])} but not the engine."
        if missing:
            text += f" Files it asked for that the build does not have: {', '.join(missing[:6])}."
        if console:
            text += " Its console says: " + " | ".join(console[:4])
        return text

    def _until_ready(self, test: Playtest, page: _Page) -> None:
        test.enter("loading the game")
        began = time.monotonic()
        error_since: Optional[float] = None
        while True:
            info = page.hub.wait_for(page.session, lambda i: i["state"] not in ("", "loading"),
                                     self._limits.pulse, page.stop)
            if info is not None:
                return
            now = time.monotonic()
            errors = (page.hub.info(page.session) or {}).get("errors") or []
            if errors and error_since is None:
                error_since = now
            stuck = error_since is not None and now - error_since > self._limits.error_grace
            if stuck or now - began > self._limits.ready:
                text = f"The game never finished loading (waited {now - began:.0f} s)."
                if errors:
                    text += " Errors: " + " | ".join(_one_line(error) for error in errors[:4])
                raise PlaytestFailure(text)
            try:  # its answer carries the state and any new error, even when it is a refusal
                page.hub.send(page.session, "status", timeout=5 * self._limits.pulse, cancel=page.stop)
            except BridgeError as exc:
                if exc.code not in ("command", "timeout", "reloaded"):
                    raise

    # --- Playing
    def _steps(self, test: Playtest, page: _Page, runs: List[Dict[str, Any]]) -> None:
        total = sum(step["seconds"] for step in test.steps)
        every = max(0.25, total / 12)
        if test.capture != "steps":
            runs.append(self._run(page, test.steps, every))
            if test.capture:
                self._shoot(test, page, "end")
            return
        count = len(test.steps)
        stride = -(-count // MAX_FRAMES)
        for index, step in enumerate(test.steps, 1):
            test.enter(f"playing step {index} of {count}")
            runs.append(self._run(page, [step], every))
            over = runs[-1].get("stopped") != "completed"
            if over or index == count or (count - index) % stride == 0:
                self._shoot(test, page, f"step_{index}")
            if over:
                return

    def _run(self, page: _Page, steps: List[Dict[str, Any]], every: float) -> Dict[str, Any]:
        # Held afterwards: the picture shows the very moment the run ended on.
        args = {"steps": steps, "sample_every": every, "hold": True}
        result = self._command(page, "run", args, self._limits.run)
        if not isinstance(result, dict):
            raise PlaytestFailure("The page's answer made no sense")
        return result

    def _shoot(self, test: Playtest, page: _Page, name: str) -> None:
        test.enter("taking a picture")
        try:
            shot = self._command(page, "screenshot", {"width": FRAME_WIDTH}, self._limits.screenshot)
            if (not isinstance(shot, dict) or not isinstance(shot.get("base64"), str)
                    or len(shot["base64"]) > MAX_FRAME_CHARS or not str(shot.get("mime")).startswith("image/")):
                raise BridgeError("command", "the page sent no picture")
            test.add_frame(name, shot)
        except BridgeError as exc:
            if exc.code in ("cancelled", "closed"):
                raise
            test.warnings.append(f"No picture \"{name}\": {exc}")

    def _command(self, page: _Page, cmd: str, args: Dict[str, Any], timeout: float) -> Any:
        return page.hub.send(page.session, cmd, args, timeout=timeout, cancel=page.stop)

    def _last_look(self, test: Playtest, page: _Page, facts: Dict[str, Any]) -> None:
        """What the page said last; and a tab gets its game back."""
        info = page.hub.info(page.session) or {}
        facts.update(engine=info.get("engine"), backend=info.get("backend") or None, errors=info.get("errors") or [])
        _served, missing = self._server.requests(page.token)
        if missing:
            test.warnings.append("The page asked for files the build does not have: " + ", ".join(missing[:8]))
        if page.kind == TAB:
            try:
                page.hub.send(page.session, "run", {"steps": []}, timeout=self._limits.command)
            except BridgeError:
                pass  # the page lets go by itself after a while


def _one_line(error: Dict[str, Any]) -> str:
    where = f" ({error['where']})" if error.get("where") else ""
    return f"{error.get('message', '')[:240]}{where}"


def _merge(test: Playtest, runs: List[Dict[str, Any]], facts: Dict[str, Any]) -> Dict[str, Any]:
    """The runs of one playtest as one result, facts first."""
    result: Dict[str, Any] = {"summary": [], "browser": None, "backend": None, "errors": [], **facts}
    result["real_seconds"] = round(time.monotonic() - test.began, 1)
    if not runs:
        return result
    last = runs[-1]
    samples: List[Dict[str, Any]] = []
    for run in runs:
        for sample in run.get("samples") or []:
            if not samples or sample.get("t") != samples[-1].get("t") or sample.get("state") != samples[-1].get("state"):
                samples.append(sample)
    result.update(
        player=last.get("player"), stopped=last.get("stopped"),
        seconds=round(sum(run.get("seconds") or 0 for run in runs) - sum(run.get("countdown") or 0 for run in runs), 3),
        countdown=round(sum(run.get("countdown") or 0 for run in runs), 3),
        wall_ms=sum(run.get("wall_ms") or 0 for run in runs),
        top_speed_kmh=max((run["top_speed_kmh"] for run in runs if run.get("top_speed_kmh")), default=None),
        final=last.get("final"), moved=last.get("moved") or [], samples=samples,
        events=[event for run in runs for event in run.get("events") or []],
    )
    aims = [aim for run in runs for aim in run.get("aims") or []]
    if aims:
        result["aims"] = aims
    result["summary"] = summarise(result, test.entity_defs)
    return result
