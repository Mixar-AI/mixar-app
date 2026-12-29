# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Whole playtests: the real runner, server and bridge, a stand-in browser and page."""

import http.client
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from mixar.modules.game_engine.core.browser import Browser
from mixar.modules.game_engine.core.playtest import (
    DONE, FAILED, MAX_FRAMES, MAX_KEPT, MAX_WAITING, Limits, PlaytestFailure, PlaytestRunner)
from mixar.modules.game_engine.core.preview_server import PreviewServer

QUICK = Limits(hello=0.6, hello_grace=0.1, tab_hello=1.0, ready=1.5, error_grace=0.3, run=3, screenshot=1, command=1, pulse=0.05)
STEPS = [{"set": {"throttle": 1.0}, "seconds": 2.0}, {"set": {"steer": 1.0}, "seconds": 1.0}]


class Page:
    """Speaks the bridge protocol over HTTP as the engine's dev bridge does."""

    def __init__(self, url, **habits):
        self.parts = urlsplit(url)
        self.session = parse_qs(self.parts.query)["mxbridge"][0]
        self.habits = {"state": "ready", "errors": [], "loads": ("", "engine.js"), **habits}
        self.log = []
        self.time = 0.0
        self.loaded = 0
        self.closed = threading.Event()
        threading.Thread(target=self.live, daemon=True).start()

    def call(self, method, path, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.parts.port, timeout=10)
        try:
            connection.request(method, self.parts.path + path, None if payload is None else json.dumps(payload))
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def live(self):
        try:
            while not self.closed.is_set() and self.load():
                pass
        except (OSError, http.client.HTTPException):
            pass

    def load(self):
        """One life of the page; True when it was told to reload."""
        self.loaded += 1
        self.state = self.habits["state"]
        for name in self.habits["loads"]:
            self.call("GET", name)
        if self.habits.get("silent"):
            return False
        page = f"page{self.loaded}"
        about = {"session": self.session, "engine": "0.1.0", "backend": "webgpu"}
        self.call("POST", "__bridge/hello", {**about, "page": page, "state": self.state, "errors": []})
        while not self.closed.is_set():
            status, body = self.call("GET", f"__bridge/poll?session={self.session}&page={page}")
            if status == 204:
                continue
            if status != 200:
                return False
            command = json.loads(body)
            self.log.append((command["cmd"], command["args"]))
            reply = {"session": self.session, "id": command["id"], "ok": True}
            try:
                reply["result"] = self.answer(command["cmd"], command["args"])
            except RuntimeError as exc:
                reply.update(ok=False, error=str(exc))
            self.call("POST", "__bridge/reply", {**reply, "state": self.state, "errors": self.habits["errors"]})
            if command["cmd"] == "reload":
                return True
        return False

    def answer(self, cmd, args):
        if cmd == "start":
            self.state = "playing"
        elif cmd == "run":
            if self.habits.get("hang"):
                self.closed.wait(20)
            seconds = sum(step["seconds"] for step in args["steps"])
            before, self.time = self.time, self.time + seconds
            view = {"Car": {"position": [0, 0, before * 10], "rotation": [0, 0, 0, 1], "speed_kmh": 36}}
            after = {"Car": {**view["Car"], "position": [0, 0, self.time * 10]}}
            return {"stopped": self.habits.get("stopped", "completed"), "seconds": seconds, "countdown": 0, "wall_ms": 5,
                    "player": "Car", "samples": [{"t": before, "state": "playing", "vars": {}, "entities": view},
                                                 {"t": self.time, "state": "playing", "vars": {}, "entities": after}],
                    "moved": [{"id": "Car", "distance": self.time * 10}], "events": [{"event": "lap", "t": self.time}],
                    "final": {"state": self.state}, **self.habits.get("result", {})}
        elif cmd == "screenshot":
            if self.habits.get("blind"):
                raise RuntimeError("This page has no renderer that can take a picture")
            return {"mime": "image/jpeg", "base64": "AAAA", "width": 640, "height": 360, "at": self.time}
        elif cmd == "status" and self.state == "loading":
            raise RuntimeError("The game has not loaded yet")
        return {}


class Browsers:
    """The ``browser`` module's stand-in: "launching" opens a ``Page``."""

    def __init__(self, found=True, dies=False, **habits):
        self.found, self.dies, self.habits = found, dies, habits
        self.pages, self.stopped, self.urls = [], [], []

    def find_browser(self):
        return Browser("Chrome", "/chrome") if self.found else None

    def launch_headless(self, url, _browser):
        self.urls.append(url)
        page = None if self.dies else Page(url, **self.habits)
        self.pages.append(page)
        handle = type("Handle", (), {})()
        handle.page = page
        handle.alive = lambda: page is not None and not page.closed.is_set()
        handle.console = lambda: ["Uncaught SyntaxError: Unexpected token (script_door.js:12)"]
        handle.last_words = lambda: "Running as root without --no-sandbox is not supported"
        return handle

    def stop(self, handle):
        self.stopped.append(handle)
        if handle.page:
            handle.page.closed.set()


@pytest.fixture
def server(tmp_path):
    (tmp_path / "index.html").write_text("<title>game</title>", encoding="utf-8")
    (tmp_path / "engine.js").write_text("export {};", encoding="utf-8")
    srv = PreviewServer()
    srv.folder = str(tmp_path)
    srv.start(srv.folder)
    yield srv
    srv.stop()


def play(server, browsers, open_tab=None, seconds=8, **options):
    runner = PlaytestRunner(server, open_tab, browsers, QUICK)
    test = runner.begin(server.folder, options.pop("steps", STEPS), **options)
    finish(test, seconds)
    return test, test.report()


def finish(test, seconds=8):
    deadline = time.monotonic() + seconds
    while not test.finished:
        assert time.monotonic() < deadline, test.report()
        time.sleep(0.01)


def test_a_playtest_in_a_browser_of_our_own(server):
    browsers = Browsers()
    test, report = play(server, browsers, entity_defs={"Car": {"vehicle": {}}}, warnings=["w"])
    result = report["result"]
    assert (report["status"], "error" in report) == (DONE, False)
    assert [cmd for cmd, _args in browsers.pages[0].log] == ["start", "run", "screenshot"]
    assert browsers.pages[0].log[0][1] == {"hold": True}
    run = browsers.pages[0].log[1][1]
    assert (run["steps"], run["hold"]) == (STEPS, True)
    assert result["summary"][0].startswith("Car moved 30.0 m forward")
    assert (result["browser"], result["browser_name"], result["backend"], result["engine"]) == \
        ("headless", "Chrome", "webgpu", "0.1.0")
    assert (result["seconds"], result["stopped"], result["warnings"]) == (3.0, "completed", ["w"])
    assert result["frames"] == [{"name": "end", "at": 3.0}]
    assert test.frame("end")["base64"] == "AAAA" and test.frame("nope") is None
    assert len(browsers.stopped) == 1
    # The page's address and session are gone with it, the preview is not.
    assert server.hub.newest() is None
    assert server.current() is not None
    assert server.current().token not in browsers.urls[0]
    json.dumps(report)


def test_an_aim_goes_to_the_page_and_what_was_there_comes_back(server):
    seen = {"t": 0, "aim": "Duck", "x": 0.5, "y": 0, "visible": True, "under": "Crate"}
    steps = [{"set": {}, "seconds": 1.0, "aim": "Duck"}, {"set": {"fire": 1.0}, "seconds": 0.1}]
    browsers = Browsers(result={"aims": [seen]})
    _test, report = play(server, browsers, steps=steps, capture="steps")
    assert [args["steps"] for cmd, args in browsers.pages[0].log if cmd == "run"] == [[steps[0]], [steps[1]]]
    assert report["result"]["aims"] == [seen, seen]
    assert "Crate was in front of Duck at 0.0 s, when the steps aimed at it" in report["result"]["summary"]
    _test, plain = play(server, Browsers())
    assert "aims" not in plain["result"]


def test_a_picture_after_every_step_and_none_at_all(server):
    browsers = Browsers()
    _test, report = play(server, browsers, capture="steps")
    result = report["result"]
    assert [frame["name"] for frame in result["frames"]] == ["step_1", "step_2"]
    assert [cmd for cmd, _ in browsers.pages[0].log] == ["start", "run", "screenshot", "run", "screenshot"]
    assert [sample["t"] for sample in result["samples"]] == [0, 2, 3]  # the seam is not doubled
    assert (result["seconds"], len(result["events"])) == (3.0, 2)
    assert "30.0 m" in result["summary"][0]
    many = [{"set": {}, "seconds": 0.1}] * 20
    assert len(play(server, Browsers(), capture="steps", steps=many)[1]["result"]["frames"]) <= MAX_FRAMES
    quiet = Browsers()
    assert play(server, quiet, capture="")[1]["result"]["frames"] == []
    assert [cmd for cmd, _ in quiet.pages[0].log] == ["start", "run"]


def test_a_game_that_ends_early_ends_the_steps(server):
    browsers = Browsers(stopped="won")
    _test, report = play(server, browsers, capture="steps")
    assert [frame["name"] for frame in report["result"]["frames"]] == ["step_1"]


def test_no_picture_is_a_warning_not_a_failure(server):
    _test, report = play(server, Browsers(blind=True))
    assert report["status"] == DONE
    assert "no renderer" in report["result"]["warnings"][0]


def test_without_a_browser_the_live_tab_reloads_first(server):
    tab = Page(f"{server.current().url}?mxbridge=tab-1")
    deadline = time.monotonic() + 3
    while server.hub.newest("tab-") is None and time.monotonic() < deadline:
        time.sleep(0.01)
    opened = []
    _test, report = play(server, Browsers(found=False), opened.append)
    assert (report["status"], report["result"]["browser"], opened) == (DONE, "tab", [])
    assert tab.loaded == 2  # it may have shown the build before this one
    assert [cmd for cmd, _ in tab.log] == ["reload", "start", "run", "screenshot", "run"]
    assert tab.log[-1][1] == {"steps": []}  # the player gets the game back


def test_without_a_tab_either_one_is_opened(server):
    opened = []
    _test, report = play(server, Browsers(found=False), lambda url: opened.append(Page(url)))
    assert (report["status"], report["result"]["browser"], len(opened)) == (DONE, "tab", 1)
    assert opened[0].session.startswith("tab-")
    _test, report = play(server, Browsers(), lambda url: opened.append(Page(url)), browser="tab")
    assert report["result"]["browser"] == "tab"


def test_nowhere_to_play(server):
    for browser in ("auto", "headless"):
        _test, report = play(server, Browsers(found=False), None, browser=browser)
        assert report["status"] == FAILED and "No Chrome, Edge" in report["error"]
    _test, report = play(server, Browsers(), None, browser="tab")
    assert "no browser window" in report["error"]
    _test, report = play(server, Browsers(found=False), lambda _url: None)
    assert "did not report in within 1 s" in report["error"]


def test_our_browser_dying_falls_back_to_the_tab_or_says_why(server):
    opened = []
    _test, report = play(server, Browsers(dies=True), lambda url: opened.append(Page(url)))
    assert (report["status"], report["result"]["browser"]) == (DONE, "tab")
    assert "no-sandbox" in report["result"]["warnings"][0]
    _test, report = play(server, Browsers(dies=True), None)
    assert report["status"] == FAILED and "Chrome closed at once" in report["error"]


def test_a_page_that_never_reports_in_says_what_is_known(server):
    browsers = Browsers(silent=True, loads=("", "missing.js"))
    _test, report = play(server, browsers)
    error = report["error"]
    assert report["status"] == FAILED
    assert "did not report in within" in error and "not the engine" in error
    assert "missing.js" in error and "script_door.js:12" in error
    assert len(browsers.stopped) == 1


def test_a_script_that_cannot_run_is_not_waited_for(server):
    runner = PlaytestRunner(server, None, Browsers(silent=True), QUICK._replace(hello=30))
    test = runner.begin(server.folder, STEPS)
    finish(test, 3)
    assert "Uncaught SyntaxError" in test.report()["error"]


def test_a_game_that_never_gets_ready_fails_with_its_errors(server):
    broken = Browsers(state="loading", errors=[{"message": "scene.glb is damaged", "where": "shell"}])
    began = time.monotonic()
    _test, report = play(server, broken)
    assert report["status"] == FAILED
    assert "never finished loading" in report["error"] and "scene.glb is damaged (shell)" in report["error"]
    assert report["result"]["errors"][0]["message"] == "scene.glb is damaged"
    assert time.monotonic() - began < QUICK.ready  # the error made it give up early
    _test, report = play(server, Browsers(state="loading"))
    assert "never finished loading" in report["error"]


def test_a_command_that_hangs_a_browser_that_closes_and_a_cancel(server):
    _test, report = play(server, Browsers(hang=True))
    assert report["status"] == FAILED and "did not answer 'run'" in report["error"]
    browsers = Browsers(hang=True)
    runner = PlaytestRunner(server, None, browsers, QUICK._replace(run=20))
    test = runner.begin(server.folder, STEPS)
    wait_for_run(browsers, 0)
    browsers.pages[0].closed.set()
    finish(test)
    assert "browser closed in the middle" in test.report()["error"]
    test = runner.begin(server.folder, STEPS)
    waiting = runner.begin(server.folder, STEPS)
    wait_for_run(browsers, 1)
    assert test.report()["status"] == "running" and test.report()["stage"] and waiting.report()["status"] == "starting"
    assert runner.cancel_all() == 2
    finish(test)
    finish(waiting)
    assert "cancelled" in test.report()["error"] and "cancelled" in waiting.report()["error"]
    assert len(browsers.stopped) == len(browsers.pages) == 2 and not runner.busy()


def test_a_cancelled_playtest_that_is_handed_the_turn_opens_nothing(server):
    """The turn may come free before a waiting playtest has looked at its cancel."""
    browsers, tabs = Browsers(), []
    runner = PlaytestRunner(server, tabs.append, browsers, QUICK)
    with runner._turn:
        tests = [runner.begin(server.folder, STEPS), runner.begin(server.folder, STEPS, browser="tab")]
        assert runner.cancel_all() == 2
    for test in tests:
        finish(test)
        assert test.report()["error"] == "The playtest was cancelled"
    assert (browsers.pages, tabs, runner.busy()) == ([], [], False)


def test_every_playtest_is_cancelled_before_the_turn_comes_free(server):
    browsers = Browsers(hang=True)
    runner = PlaytestRunner(server, None, browsers, QUICK._replace(run=20))
    test, waiting = runner.begin(server.folder, STEPS), runner.begin(server.folder, STEPS)
    wait_for_run(browsers, 0)
    mark = test.cancel.set

    def and_dawdle():  # the thread that cancels is held up between the first flag and the next
        mark()
        finish(test)
        time.sleep(0.4)
    test.cancel.set = and_dawdle
    assert runner.cancel_all() == 2
    finish(waiting)
    assert waiting.report()["error"] == "The playtest was cancelled"
    assert len(browsers.pages) == len(browsers.stopped) == 1


@pytest.mark.parametrize("moment", ["looking for a browser", "starting it"])
def test_a_cancel_on_the_way_to_a_browser(server, moment):
    """The turn is taken, the browser is not there yet: no browser, and no tab instead of it."""
    tabs, launched = [], []

    class Late(Browsers):
        def find_browser(self):
            if moment == "looking for a browser":
                runner.cancel_all()
            return super().find_browser()

        def launch_headless(self, url, browser):
            launched.append(url)
            runner.cancel_all()
            raise OSError("it would not start")
    runner = PlaytestRunner(server, tabs.append, Late(), QUICK)
    test = runner.begin(server.folder, STEPS)
    finish(test)
    assert test.report()["error"] == "The playtest was cancelled"
    assert (len(launched), tabs) == (int(moment == "starting it"), [])


def wait_for_run(browsers, index):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if len(browsers.pages) > index and any(cmd == "run" for cmd, _ in browsers.pages[index].log):
            return
        time.sleep(0.01)
    pytest.fail("the page was never asked to run")


def test_stopping_the_preview_ends_a_playtest(server):
    browsers = Browsers(hang=True)
    runner = PlaytestRunner(server, None, browsers, QUICK._replace(run=20))
    test = runner.begin(server.folder, STEPS)
    wait_for_run(browsers, 0)
    server.stop()
    finish(test)
    assert test.report()["error"] == "The preview was stopped"
    assert len(browsers.stopped) == 1


def test_playtests_are_bounded(server):
    runner = PlaytestRunner(server, None, Browsers(found=False), QUICK)
    first = runner.begin(server.folder, STEPS)
    finish(first)
    for _ in range(MAX_KEPT + 3):
        finish(runner.begin(server.folder, STEPS))
    assert runner.get(first.id) is None
    assert len(runner._tests) <= MAX_KEPT
    busy = PlaytestRunner(server, None, Browsers(hang=True), QUICK)
    for _ in range(MAX_WAITING):
        busy.begin(server.folder, STEPS)
    with pytest.raises(PlaytestFailure):
        busy.begin(server.folder, STEPS)
    busy.cancel_all()


def test_odd_answers_never_leave_it_running(server):
    _test, report = play(server, Browsers(result={"samples": 7, "events": {"a": 1}, "seconds": "x"}))
    assert report["status"] == FAILED
