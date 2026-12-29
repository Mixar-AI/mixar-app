# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The zip is written behind the window's back: the call returns at once, and
the user is told when the file is there, or that it is not."""

import sys
import threading
import time
import types
import zipfile

import pytest

from mixar.modules.common.notifications.store import get_notification_store
from mixar.modules.game_engine.core import agent_api, api_build, build, bundle


class App:
    def __init__(self):
        self.background, self.running = False, []
        self.timers = types.SimpleNamespace(is_registered=lambda fn: fn in self.running,
                                            register=lambda fn, **_options: self.running.append(fn))

    def tick(self):
        for timer in list(self.running):
            if timer() is None:
                self.running.remove(timer)


@pytest.fixture
def app(monkeypatch, tmp_path):
    app = App()
    monkeypatch.setitem(sys.modules, "bpy", types.SimpleNamespace(app=app))
    folder = tmp_path / "build"
    folder.mkdir()
    (folder / "index.html").write_text("<h1>")
    info = types.SimpleNamespace(folder=str(folder), files=[("index.html", 4, "aa")], title="Canyon Run", build_id="b1")
    monkeypatch.setattr(build, "ensure", lambda scene=None: (info, {"ok": True}))
    app.downloads = tmp_path / "jane" / "Downloads"
    monkeypatch.setattr("mixar.modules.space_mixie_chat.core.agent_export.resolve_export_folder",
                        lambda _kind: str(app.downloads))
    monkeypatch.setattr(api_build, "_writing", set())
    monkeypatch.setattr(api_build, "_written", [])
    toasts = get_notification_store()
    toasts.clear_all()
    app.told = lambda: [(item.type.value, item.title, item.body) for item in toasts.get_visible()]
    yield app
    toasts.clear_all()


@pytest.fixture
def slow(monkeypatch):
    """A big game: the write goes on until the test lets it end."""
    go_on, real = threading.Event(), bundle.write_zip

    def write(*args):
        assert go_on.wait(20)
        real(*args)

    monkeypatch.setattr(bundle, "write_zip", write)
    yield go_on
    go_on.set()


def settle(app):
    until = time.monotonic() + 10
    while api_build._writing and time.monotonic() < until:
        time.sleep(0.01)
    app.tick()


def test_the_window_never_waits_for_the_file(app, slow):
    began = time.monotonic()
    first, second = agent_api.export_game_zip(), agent_api.export_game_zip()
    assert time.monotonic() - began < 0.2
    assert first["ok"] and (first["status"], first["folder"]) == ("writing", "downloads")
    assert (first["file"], second["file"]) == ("Canyon Run.zip", "Canyon Run_2.zip"), "two that are not there yet"
    assert "jane" not in str(first)
    app.tick()
    assert app.told() == [] and app.running == [api_build._tell]
    slow.set()
    settle(app)
    assert {path.name for path in app.downloads.iterdir()} == {first["file"], second["file"]}
    with zipfile.ZipFile(app.downloads / first["file"]) as archive:
        assert archive.namelist() == ["index.html"]
    assert [kind for kind, _title, _body in app.told()] == ["success"] * 2
    assert "Canyon Run" in app.told()[0][1] and "Downloads" in app.told()[0][2]
    app.tick()
    assert app.running == [], "the timer ends with the last zip"


def test_a_failure_reaches_the_user_and_names_no_path(app, monkeypatch):
    def refuse(_folder, _files, target):
        raise PermissionError(f"cannot write {target}")

    monkeypatch.setattr(bundle, "write_zip", refuse)
    assert agent_api.export_game_zip()["status"] == "writing"
    settle(app)
    ((kind, _title, body),) = app.told()
    assert kind == "error" and "PermissionError" in body and "jane" not in body


def test_no_zip_is_lost_when_it_ends_during_a_tick(app, slow, monkeypatch):
    tell, more = api_build._tell, []

    class Written(list):
        def __bool__(self):
            if not more:
                more.append(1)
                slow.set()
                until = time.monotonic() + 10
                while api_build._writing and time.monotonic() < until:
                    time.sleep(0.01)
                return False  # looked just before it ended
            return len(self) > 0

    monkeypatch.setattr(api_build, "_written", Written())
    agent_api.export_game_zip()
    assert tell() is not None, "the timer must come back for it"
    assert tell() is None and len(app.told()) == 1


def test_a_process_without_a_window_waits_for_it(app, monkeypatch):
    app.background = True
    answer = agent_api.export_game_zip()
    assert answer["status"] == "done" and (app.downloads / answer["file"]).is_file() and app.running == []
    monkeypatch.setattr(bundle, "write_zip", lambda *_args: (_ for _ in ()).throw(OSError("/Users/jane/x")))
    failed = agent_api.export_game_zip()
    assert not failed["ok"] and "OSError" in failed["error"] and "jane" not in failed["error"]
