# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The agent API over the preview: JSON-safe, never raising, and never a local path."""

import json
import sys
import time
import types

import pytest

from mixar.modules.game_engine.core import api_preview, playtest, preview_server
from test_playtest_runner import QUICK, Browsers, Page, finish


class Bpy:
    """Only what the API touches."""

    def __init__(self, background=False):
        self.opened, self.timers = [], []
        self.app = types.SimpleNamespace(background=background, timers=types.SimpleNamespace(
            is_registered=lambda fn: fn in self.timers, unregister=self.timers.remove,
            register=lambda fn, **_kwargs: self.timers.append(fn)))
        self.ops = types.SimpleNamespace(wm=types.SimpleNamespace(url_open=self.url_open))

    def url_open(self, url):
        self.opened.append(url)
        return {'FINISHED'}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The API with a fake build module, a fake ``bpy`` and a stand-in browser."""
    folder = tmp_path / "secret-user-folder"
    folder.mkdir()
    (folder / "index.html").write_text("<title>game</title>", encoding="utf-8")
    (folder / "engine.js").write_text("", encoding="utf-8")
    (folder / "game.json").write_text(json.dumps({
        "input": {"actions": {"honk": {"keys": ["KeyH"]}}},
        "entities": [{"id": "Car", "components": {"vehicle": {"forward": "-z"}}}]}), encoding="utf-8")
    info = types.SimpleNamespace(folder=str(folder), build_id="b1", files=[], title="Game")
    build = types.ModuleType("build")
    build.answer = (info, {"ok": True})
    build.calls = 0

    def ensure(scene=None):
        build.calls += 1
        if isinstance(build.answer, Exception):
            raise build.answer
        return build.answer
    build.ensure = ensure
    name = "mixar.modules.game_engine.core.build"
    monkeypatch.setitem(sys.modules, name, build)
    monkeypatch.setattr(sys.modules["mixar.modules.game_engine.core"], "build", build, raising=False)
    bpy = Bpy()
    monkeypatch.setattr(api_preview, "bpy", bpy)
    monkeypatch.setattr("mixar.modules.common.render_coordinator.core.busy", lambda: False)
    browsers = Browsers()
    server = preview_server.get_server()
    monkeypatch.setattr(api_preview, "_runner",
                        playtest.PlaytestRunner(server, api_preview._tab_requests.put, browsers, QUICK))
    monkeypatch.setattr(api_preview, "_unattended_runner", playtest.PlaytestRunner(server, None, browsers, QUICK))
    yield types.SimpleNamespace(build=build, bpy=bpy, browsers=browsers, folder=str(folder), monkeypatch=monkeypatch)
    api_preview.stop_preview()


def clean(answer, world):
    text = json.dumps(answer)
    assert "secret-user-folder" not in text and "Traceback" not in text
    return answer


def test_the_surface_is_the_contract():
    assert api_preview.__all__ == ["preview_game", "stop_preview", "start_playtest", "playtest_status", "playtest_frame"]


def test_preview_opens_the_users_browser_with_a_bridge(world):
    first = clean(api_preview.preview_game(), world)
    assert (first["ok"], first["build_id"], first["opened"]) == (True, "b1", True)
    assert first["url"].startswith("http://127.0.0.1:") and "mxbridge" not in first["url"]
    assert world.bpy.opened[0].startswith(first["url"] + "?mxbridge=tab-")
    again = api_preview.preview_game(open_browser=False)
    assert (again["url"], again["opened"], len(world.bpy.opened)) == (first["url"], False, 1)
    assert api_preview.preview_state() == {"running": True, "url": first["url"]}
    assert api_preview.stop_preview() == {"ok": True, "was_running": True}
    assert api_preview.stop_preview() == {"ok": True, "was_running": False}
    assert api_preview.preview_state() == {"running": False, "url": None}


def test_a_whole_playtest_through_the_api(world):
    begun = clean(api_preview.start_playtest([{"set": {"throttle": 1, "honk": 1, "fly": 1}, "seconds": 2}]), world)
    assert begun["ok"] and begun["warnings"] == ['The game has no action "fly"']
    assert api_preview._pump in world.bpy.timers
    finish(api_preview._find(begun["playtest_id"]))
    report = clean(api_preview.playtest_status(begun["playtest_id"]), world)
    assert (report["ok"], report["status"]) == (True, "done")
    assert "moved 20.0 m backward" in report["result"]["summary"][0]  # the model's front is -z
    frame = clean(api_preview.playtest_frame(begun["playtest_id"], "end"), world)
    assert frame == {"ok": True, "mime": "image/jpeg", "base64": "AAAA", "width": 640, "height": 360, "at": 2.0}
    assert api_preview._pump() is None  # nothing to do: the timer ends


def test_the_timer_opens_the_tab_a_worker_asks_for(world):
    world.browsers.found = False
    pages = []

    def url_open(url):
        pages.append(Page(url))
        return {'FINISHED'}
    world.bpy.ops.wm.url_open = url_open
    begun = api_preview.start_playtest([])
    test = api_preview._find(begun["playtest_id"])
    while not pages:
        assert api_preview._pump() is not None or test.finished
        assert not test.finished, test.report()
    finish(test)
    assert api_preview.playtest_status(begun["playtest_id"])["result"]["browser"] == "tab"


def test_a_tab_asked_for_is_not_opened_once_the_preview_was_stopped(world):
    world.browsers.found = False
    test = api_preview._find(api_preview.start_playtest([])["playtest_id"])
    deadline = time.monotonic() + 5
    while api_preview._tab_requests.empty():  # the worker has asked, the timer has not come round
        assert time.monotonic() < deadline and not test.finished, test.report()
        time.sleep(0.01)
    assert api_preview.stop_preview()["was_running"]
    finish(test)
    assert api_preview._pump() is None and world.bpy.opened == []


def test_an_unattended_app_uses_only_its_own_browser(world):
    world.monkeypatch.setattr(api_preview, "bpy", Bpy(background=True))
    assert api_preview.preview_game()["opened"] is False
    begun = api_preview.start_playtest([])
    finish(api_preview._find(begun["playtest_id"]))
    assert api_preview.playtest_status(begun["playtest_id"])["status"] == "done"
    assert api_preview.bpy.timers == []


def test_bad_calls_are_answers_and_cost_no_build(world):
    for arguments in ({"steps": "go"}, {"steps": [{"seconds": -1}]}, {"steps": [], "capture": "always"},
                      {"steps": [], "capture": []}, {"steps": [], "browser": "firefox"}, {"steps": [], "browser": []}):
        answer = clean(api_preview.start_playtest(**arguments), world)
        assert answer["ok"] is False and answer["error"]
    assert world.build.calls == 0
    assert api_preview.playtest_status("nope")["ok"] is False
    assert api_preview.playtest_status(None)["ok"] is False
    assert api_preview.playtest_frame("nope", "end")["ok"] is False


def test_a_failed_build_is_passed_on_and_a_crash_is_not_leaked(world):
    world.build.answer = (None, {"ok": False, "error": "The scene is empty", "errors": ["e"]})
    for call in (api_preview.preview_game, lambda: api_preview.start_playtest([])):
        assert clean(call(), world) == {"ok": False, "error": "The scene is empty", "errors": ["e"]}
    world.build.answer = RuntimeError(f"cannot write {world.folder}")
    for call in (api_preview.preview_game, lambda: api_preview.start_playtest([])):
        answer = clean(call(), world)
        assert answer["ok"] is False and "RuntimeError" in answer["error"]
    world.build.answer = (types.SimpleNamespace(folder=world.folder + "/gone", build_id="b"), {})
    assert clean(api_preview.preview_game(), world)["ok"] is False


def test_shutdown_at_exit_leaves_bpy_alone(world):
    api_preview.preview_game(open_browser=False)
    world.monkeypatch.setattr(api_preview, "bpy", None)  # freed by then
    api_preview.shutdown(app_exit=True)
    assert preview_server.current() is None
