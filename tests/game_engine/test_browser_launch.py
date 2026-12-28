# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Finding, starting and ending a playtest's own browser. No real browser runs here."""

import json
import os
import subprocess
import sys
import time

import pytest

from mixar.modules.game_engine.core import browser
from mixar.modules.game_engine.core.browser import Browser, arguments, console_lines, find_browser

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
WIN_ENV = {"PROGRAMFILES": r"C:\Program Files", "PROGRAMFILES(X86)": r"C:\Program Files (x86)",
           "LOCALAPPDATA": r"C:\Users\a\AppData\Local"}


def on(platform, files=(), env=None, path=None):
    return find_browser(platform, env or {}, is_file=lambda name: name in files, which=(path or {}).get)


def test_macos_finds_app_bundles_and_prefers_chrome():
    edge = "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
    assert on("darwin", {edge, CHROME}) == Browser("Google Chrome", CHROME)
    assert on("darwin", {edge}).name == "Microsoft Edge"
    mine = "/Users/a/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
    assert on("darwin", {mine}, {"HOME": "/Users/a"}) == Browser("Brave", mine)
    assert on("darwin", {"/Applications/Arc.app/Contents/MacOS/Arc"}) is None


def test_windows_looks_in_every_install_root_whatever_the_case():
    edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    chrome = r"C:\Users\a\AppData\Local\Google\Chrome\Application\chrome.exe"
    assert on("win32", {edge}, WIN_ENV) == Browser("Microsoft Edge", edge)
    assert on("win32", {edge, chrome}, WIN_ENV).path == chrome
    assert on("win32", {edge}, {}) is None


def test_linux_uses_the_path():
    assert on("linux", path={"chromium": "/usr/bin/chromium"}) == Browser("Chromium", "/usr/bin/chromium")
    assert on("linux") is None


def test_the_command_line_is_unseen_quiet_and_private():
    url = "http://127.0.0.1:1/t/?mxbridge=s"
    for platform in ("darwin", "win32", "linux"):
        flags = arguments("/tmp/profile", url, platform)
        assert flags[-1] == url
        for flag in ("--headless=new", "--user-data-dir=/tmp/profile", "--no-first-run", "--no-default-browser-check",
                     "--disable-extensions", "--mute-audio", "--window-size=1280,720", "--use-mock-keychain"):
            assert flag in flags
        # Chrome keeps only the last of a repeated switch.
        assert len({flag.split("=")[0] for flag in flags}) == len(flags)
        assert not any("remote-debugging" in flag or "no-sandbox" in flag for flag in flags)


def test_only_the_local_preview_may_be_opened(monkeypatch):
    monkeypatch.setattr(browser.subprocess, "Popen", lambda *a, **k: pytest.fail("started"))
    for url in ("https://example.com/", "http://example.com/", "file:///etc/passwd", "http://127.0.0.1.evil.example/",
                "javascript:1", "--version"):
        with pytest.raises(ValueError):
            browser.launch_headless(url, Browser("Chrome", CHROME))


def test_the_pages_console_is_read_from_the_log():
    log = ('[1:2:1223/1.1:INFO:chrome/x.cc:247] No policy.\n'
           '[1:2:1223/1.2:INFO:CONSOLE:8] "Uncaught SyntaxError: Unexpected token \'}\'", source: '
           'http://127.0.0.1:64055/tok/script_door.js (12)\n'
           '[1:2:1223/1.2:INFO:CONSOLE(8)] "two\nlines, "quoted"", source: http://127.0.0.1:64055/tok/ (3)\n'
           '[1:2:1223/1.2:INFO:CONSOLE(8)] "two\nlines, "quoted"", source: http://127.0.0.1:64055/tok/ (3)\n')
    assert console_lines(log) == ["Uncaught SyntaxError: Unexpected token '}' (script_door.js:12)",
                                  'two\nlines, "quoted" (index.html:3)']


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """A "browser" that starts a child of its own and sleeps, as a real one has helpers."""
    monkeypatch.setattr(browser.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(browser.tempfile, "tempdir", str(tmp_path))
    child = "import time; time.sleep(60)"
    code = (f"import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', {child!r}]); "
            "print('child', p.pid, file=sys.stderr, flush=True); time.sleep(60)")
    monkeypatch.setattr(browser, "arguments", lambda profile, url, platform=None: ["-c", code])
    return Browser("Stand-in", sys.executable)


def wait_until(test, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if test():
            return True
        time.sleep(0.02)
    return False


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_stop_ends_the_whole_tree_and_removes_the_profile(stand_in, monkeypatch):
    ours = browser.launch_headless("http://127.0.0.1:1/t/", stand_in)
    assert ours.alive()
    assert os.path.basename(ours.root).startswith(browser.ROOT_PREFIX)
    assert os.getpgid(ours.process.pid) == ours.process.pid != os.getpgid(0)
    assert wait_until(lambda: "child" in ours.last_words())
    child = int(ours.last_words().split()[1])
    browser.stop(ours)
    assert not ours.alive()
    assert wait_until(lambda: gone(child))
    assert not os.path.exists(ours.root)
    monkeypatch.setattr(browser, "_kill", lambda *_a: pytest.fail("killed twice: the pid may be someone else's"))
    browser.stop(ours)
    browser.stop_all()


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_quitting_the_app_ends_it_at_once(stand_in):
    ours = browser.launch_headless("http://127.0.0.1:1/t/", stand_in)
    began = time.monotonic()
    browser.stop_all(wait=False)
    assert not ours.alive() and time.monotonic() - began < 2


def test_a_browser_that_cannot_start_leaves_nothing_behind(tmp_path, monkeypatch):
    monkeypatch.setattr(browser.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(OSError):
        browser.launch_headless("http://127.0.0.1:1/t/", Browser("None", str(tmp_path / "missing")))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX process checks")
def test_the_sweep_touches_only_what_a_crashed_app_left(tmp_path):
    def left(name, app, pid=1):
        root = tmp_path / (browser.ROOT_PREFIX + name)
        root.mkdir()
        (root / "owner.json").write_text(json.dumps({"app": app, "browser": pid}), encoding="utf-8")
        return root
    done = subprocess.Popen([sys.executable, "-c", ""])
    done.wait()
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        ours, stale = left("ours", os.getpid()), left("stale", done.pid, bystander.pid)
        other = tmp_path / "someone-elses"
        other.mkdir()
        orphan_root = left("orphan", done.pid)
        orphan = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(orphan_root)],
                                  start_new_session=True)
        (orphan_root / "owner.json").write_text(json.dumps({"app": done.pid, "browser": orphan.pid}), encoding="utf-8")
        browser.sweep(str(tmp_path))
        assert ours.exists() and other.exists()
        assert not stale.exists() and not orphan_root.exists()
        assert orphan.wait(5) != 0
        assert bystander.poll() is None  # its command line does not name our folder
    finally:
        bystander.kill()
        bystander.wait()
