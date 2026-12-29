# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The app quits in the middle of playtests: no browser outlives it. Each case
is a real process that really exits; its "browser" is a sleeping stand-in."""

import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from mixar.modules.game_engine.core import browser
from mixar.modules.game_engine.core.browser import Browser

REPO = Path(__file__).parents[2]
pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in browser is a shell script")

APP = """
    import atexit, os, sys, time
    sys.path[:0] = [{repo!r}, {repo!r} + "/src/scripts"]
    import conftest
    atexit.register(time.sleep, {rest})  # registered first, so it runs last: the rest of the app's own exit
    from mixar.modules.game_engine.core import browser, playtest, preview_server
    found = browser.Browser("Stand-in", {stand_in!r})
    browser.find_browser = lambda *_args, **_kwargs: found
    server = preview_server.get_server()
    server.start({build!r})
    runner = playtest.PlaytestRunner(server, None)
    for _ in range({playtests}):
        runner.begin({build!r}, [{{"seconds": 1}}])
    until = time.monotonic() + 10
    while {wait_for_first} and not browser._running and time.monotonic() < until:
        time.sleep(0.01)
    print("quitting with", len(browser._running), flush=True)
"""


@pytest.fixture
def pids(tmp_path):
    """Each stand-in notes its pid; whatever is left at the end is ended here."""
    folder = tmp_path / "pids"
    folder.mkdir()
    yield folder
    for one in folder.iterdir():
        try:
            os.kill(int(one.name), signal.SIGKILL)
        except ProcessLookupError:
            pass


def alive(folder):
    found = []
    for one in folder.iterdir():
        try:
            os.kill(int(one.name), 0)
            found.append(one.name)
        except ProcessLookupError:
            pass
    return found


def quit_app(tmp_path, pids, **values):
    stand_in = tmp_path / "stand-in"
    stand_in.write_text(f'#!/bin/sh\n: > "{pids}/$$"\nexec sleep 60\n')
    stand_in.chmod(0o755)
    build = tmp_path / "build"
    build.mkdir()
    (build / "index.html").write_text("<h1>")
    script = textwrap.dedent(APP).format(repo=str(REPO), stand_in=str(stand_in), build=str(build), **values)
    env = {**os.environ, "TMPDIR": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-c", script], cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    time.sleep(0.3)  # one that had just been started gets to write its pid
    return done.stdout


@pytest.mark.parametrize("playtests", [1, 2, 4])
def test_a_quit_leaves_no_browser_whatever_is_queued(tmp_path, pids, playtests):
    said = quit_app(tmp_path, pids, rest=1.0, playtests=playtests, wait_for_first=True)
    assert "quitting with 1" in said
    assert alive(pids) == [] and not list(tmp_path.glob("mixar-playtest-*")), said


def test_a_quit_as_the_first_browser_starts(tmp_path, pids):
    quit_app(tmp_path, pids, rest=1.0, playtests=2, wait_for_first=False)
    assert alive(pids) == [] and not list(tmp_path.glob("mixar-playtest-*"))


def test_nothing_starts_once_the_app_is_closing(monkeypatch, tmp_path):
    monkeypatch.setattr(browser, "_closing", True)
    monkeypatch.setattr(browser.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(OSError, match="closing"):
        browser.launch_headless("http://127.0.0.1:1/t/", Browser("Stand-in", "/bin/sleep"))
    assert browser._running == {} and list(tmp_path.iterdir()) == []


def test_a_browser_caught_mid_start_is_ended(monkeypatch, tmp_path):
    """The exit comes while ``Popen`` is still at work, and gives up waiting for it."""
    monkeypatch.setattr(browser, "_closing", False)
    monkeypatch.setattr(browser.tempfile, "tempdir", str(tmp_path))
    real, started, go_on, ended = subprocess.Popen, threading.Event(), threading.Event(), []

    def slow(command, **kwargs):
        started.set()
        assert go_on.wait(10)
        ended.append(real(["/bin/sleep", "60"], **kwargs))
        return ended[0]

    monkeypatch.setattr(browser.subprocess, "Popen", slow)
    failure = []

    def launch():
        try:
            browser.launch_headless("http://127.0.0.1:1/t/", Browser("Stand-in", "/bin/sleep"))
        except OSError as exc:
            failure.append(str(exc))

    worker = threading.Thread(target=launch, daemon=True)
    worker.start()
    try:
        assert started.wait(10)
        began = time.monotonic()
        browser._at_exit()
        assert time.monotonic() - began < 5, "a launch that hangs does not hold up the quit for long"
        go_on.set()
        worker.join(10)
        assert failure == ["Mixar is closing"] and ended[0].poll() is not None
        assert browser._running == {}
    finally:
        go_on.set()
        for process in ended:
            if process.poll() is None:
                process.kill()


def test_the_exit_touches_no_bpy():
    source = Path(browser.__file__).read_text(encoding="utf-8")
    assert "import bpy" not in source and "atexit.register(_at_exit)" in source
