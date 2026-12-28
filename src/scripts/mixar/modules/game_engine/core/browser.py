# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A Chromium browser of our own for a playtest: found, started unseen, stopped.

Each launch gets a fresh temporary profile and its own process group, so
``stop`` ends exactly what ``launch_headless`` started and never the user's
browser. Everything here blocks on processes or files: call it from a worker
thread (``stop_all(wait=False)`` excepted). No ``bpy``.
"""

from __future__ import annotations

import atexit
import json
import ntpath
import os
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional
from urllib.parse import urlsplit

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)

ROOT_PREFIX = "mixar-playtest-"
_OWNER_FILE = "owner.json"
_LOG_FILE = "browser.log"
_LOG_LIMIT = 256 * 1024


# A list: the translation extractor reads a tuple of three strings as an enum item.
_WINDOWS_ROOTS = ["ProgramFiles", "ProgramFiles(x86)", "LocalAppData"]


class Browser(NamedTuple):
    name: str
    path: str


# Arc is a Chromium browser with no headless mode, so it is not here.
_MAC = (("Google Chrome", "Google Chrome"), ("Chromium", "Chromium"),
        ("Microsoft Edge", "Microsoft Edge"), ("Brave", "Brave Browser"))
_WINDOWS = (("Google Chrome", r"Google\Chrome\Application\chrome.exe"),
            ("Microsoft Edge", r"Microsoft\Edge\Application\msedge.exe"),
            ("Chromium", r"Chromium\Application\chrome.exe"),
            ("Brave", r"BraveSoftware\Brave-Browser\Application\brave.exe"))
_LINUX = (("Google Chrome", "google-chrome"), ("Google Chrome", "google-chrome-stable"),
          ("Chromium", "chromium"), ("Chromium", "chromium-browser"),
          ("Microsoft Edge", "microsoft-edge"), ("Brave", "brave-browser"))


def candidates(platform: str, env: Mapping[str, str]) -> List[Browser]:
    """Where each browser is installed on macOS and Windows, best first."""
    if platform == "darwin":
        roots = ["/Applications"]
        if env.get("HOME"):
            roots.append(posixpath.join(env["HOME"], "Applications"))
        return [Browser(name, posixpath.join(root, app + ".app", "Contents", "MacOS", app))
                for name, app in _MAC for root in roots]
    if platform.startswith("win"):
        roots = [env[key] for key in _WINDOWS_ROOTS if env.get(key)]
        return [Browser(name, ntpath.join(root, tail)) for name, tail in _WINDOWS for root in roots]
    return []


def find_browser(platform: str = sys.platform, env: Optional[Mapping[str, str]] = None,
                 is_file: Callable[[str], bool] = os.path.isfile,
                 which: Callable[[str], Optional[str]] = shutil.which) -> Optional[Browser]:
    """The first Chromium-family browser on this machine, or None. Launches nothing."""
    env = _case_blind(os.environ if env is None else env) if platform.startswith("win") else (
        os.environ if env is None else env)
    for browser in candidates(platform, env):
        if is_file(browser.path):
            return browser
    if platform != "darwin" and not platform.startswith("win"):
        for name, command in _LINUX:
            path = which(command)
            if path:
                return Browser(name, path)
    return None


def _case_blind(env: Mapping[str, str]) -> Dict[str, str]:
    """Windows names are case-blind, but a copied ``os.environ`` is upper case."""
    upper = {key.upper(): value for key, value in env.items()}
    return {key: upper[key.upper()] for key in _WINDOWS_ROOTS
            if upper.get(key.upper())}


def arguments(profile: str, url: str, platform: str = sys.platform) -> List[str]:
    """The command line after the executable."""
    flags = [
        "--headless=new", f"--user-data-dir={profile}", "--no-first-run",
        "--no-default-browser-check", "--disable-extensions", "--mute-audio",
        "--window-size=1280,720", "--hide-scrollbars",
        # Quiet: nothing phones home, and nothing asks the user anything. The
        # keychain and local-network prompts would appear in Mixar's name.
        "--disable-background-networking", "--disable-component-update", "--disable-sync",
        "--disable-default-apps", "--use-mock-keychain", "--password-store=basic",
        "--disable-features=MediaRouter,Translate",
        # Full speed, though no window is in front.
        "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
        # A machine without a usable GPU still draws, in software.
        "--ignore-gpu-blocklist", "--enable-unsafe-swiftshader",
        # The page's console, on stderr: why a page that never says hello did not.
        "--enable-logging=stderr",
    ]
    if platform != "darwin" and not platform.startswith("win"):
        flags += ["--enable-unsafe-webgpu", "--enable-features=Vulkan"]
    return [*flags, url]


class HeadlessBrowser:
    """One browser we started. ``root`` holds its profile, its log and who owns it."""

    def __init__(self, name: str, process: subprocess.Popen, root: str):
        self.name = name
        self.process = process
        self.root = root

    def alive(self) -> bool:
        return self.process.poll() is None

    def console(self, limit: int = 10) -> List[str]:
        """What the page wrote to its console, oldest first."""
        return console_lines(self._log(), limit)

    def last_words(self) -> str:
        """The last line of a browser that would not start."""
        lines = [line.strip() for line in self._log().splitlines() if line.strip()]
        return re.sub(r"^\[[^\]]*\]\s*", "", lines[-1])[:300] if lines else ""

    def _log(self) -> str:
        try:
            with open(os.path.join(self.root, _LOG_FILE), "rb") as log:
                return log.read(_LOG_LIMIT).decode("utf-8", "replace")
        except OSError:
            return ""


_CONSOLE = re.compile(r'^\[[^\]]*:CONSOLE[^\]]*\] "(.*?)", source: (\S*) \((\d+)\)', re.M | re.S)


def console_lines(log: str, limit: int = 10) -> List[str]:
    """``message (file:line)`` for every console line in a browser's log."""
    out = []
    for message, source, line in _CONSOLE.findall(log):
        where = urlsplit(source).path.rsplit("/", 1)[-1] or "index.html"
        text = f"{message.strip()[:400]} ({where}:{line})"
        if text not in out:
            out.append(text)
    return out[:limit]


# Held while a browser starts, so that whoever has it sees every browser there is.
_lock = threading.Lock()
_running: Dict[int, HeadlessBrowser] = {}
_closing = False  # the app is quitting: nothing may start any more


def launch_headless(url: str, browser: Optional[Browser] = None) -> HeadlessBrowser:
    """Open ``url`` (a loopback address only) in a browser nobody sees."""
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Only the local preview may be opened")
    browser = browser or find_browser()
    if browser is None:
        raise FileNotFoundError("No Chromium browser was found")
    sweep()
    root = tempfile.mkdtemp(prefix=ROOT_PREFIX)
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    # The app's own library paths (a bundled runtime, a preload) are not the browser's.
    env = {key: value for key, value in os.environ.items()
           if key not in ("LD_LIBRARY_PATH", "LD_PRELOAD") and not key.startswith("DYLD_")}
    try:
        with open(os.path.join(root, _LOG_FILE), "wb") as log, _lock:
            if _closing:
                raise OSError("Mixar is closing")
            process = subprocess.Popen(
                [browser.path, *arguments(os.path.join(root, "profile"), url)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log,
                cwd=root, env=env, close_fds=True, **kwargs)
            ours = HeadlessBrowser(browser.name, process, root)
            _running[process.pid] = ours
    except OSError:
        shutil.rmtree(root, ignore_errors=True)
        raise
    if _closing:  # it took longer to start than the exit waits
        stop(ours, 0.0)
        raise OSError("Mixar is closing")
    try:
        with open(os.path.join(root, _OWNER_FILE), "w", encoding="utf-8") as owner:
            json.dump({"browser": process.pid, "app": os.getpid()}, owner)
    except OSError:
        pass  # only the sweep after a crash reads it
    return ours


def stop(browser: HeadlessBrowser, wait: float = 3.0) -> None:
    """End this browser and its children, and remove its profile."""
    with _lock:
        if _running.pop(browser.process.pid, None) is None:
            return  # already stopped: its pid may belong to someone else by now
    _kill(browser.process, wait)
    _remove(browser.root)


def stop_all(wait: bool = True) -> None:
    """End every browser we started. ``wait=False`` is for the app's exit."""
    with _lock:
        browsers = list(_running.values())
    for browser in browsers:
        stop(browser, wait=3.0 if wait else 0.0)


def _kill(process: subprocess.Popen, wait: float) -> None:
    if os.name == "nt":
        # /T takes the children along; the browser's GPU and page processes are some.
        taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        try:
            subprocess.run([taskkill, "/PID", str(process.pid), "/T", "/F"], check=False, timeout=10,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            process.kill()
    else:
        if wait > 0:
            _signal_group(process.pid, signal.SIGTERM)
            try:
                process.wait(wait)
            except subprocess.TimeoutExpired:
                pass
        _signal_group(process.pid, signal.SIGKILL)  # and whatever outlived its parent
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        logger.warning("A playtest browser did not exit")


def _signal_group(pid: int, number: int) -> None:
    try:
        os.killpg(pid, number)  # its own session, so the group is its pid
    except (ProcessLookupError, PermissionError):
        pass


def _remove(root: str) -> None:
    for _attempt in range(5):
        shutil.rmtree(root, ignore_errors=True)
        if not os.path.exists(root):
            return
        time.sleep(0.2)  # Windows keeps files locked for a moment


def sweep(folder: Optional[str] = None) -> None:
    """Clean up after an app that crashed during a playtest.

    Only our own folders whose app is gone, and a browser is ended only when
    its command line names that very folder.
    """
    folder = folder or tempfile.gettempdir()
    try:
        names = [name for name in os.listdir(folder) if name.startswith(ROOT_PREFIX)]
    except OSError:
        return
    for name in names:
        root = os.path.join(folder, name)
        owner_file = os.path.join(root, _OWNER_FILE)
        try:
            with open(owner_file, encoding="utf-8") as handle:
                owner = json.load(handle)
            app, browser = int(owner["app"]), int(owner["browser"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if app == os.getpid() or _still_owned(app, owner_file):
            continue
        if os.name != "nt" and root in _command_line(browser):
            _signal_group(browser, signal.SIGKILL)
        shutil.rmtree(root, ignore_errors=True)


def _still_owned(app: int, owner_file: str) -> bool:
    if os.name == "nt":
        # os.kill(pid, 0) would END a Windows process: go by age instead. No
        # playtest lasts an hour, and a page whose app is gone closes itself.
        try:
            return time.time() - os.path.getmtime(owner_file) < 3600
        except OSError:
            return True
    try:
        os.kill(app, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _command_line(pid: int) -> str:
    try:
        return subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)], check=False, timeout=5,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _at_exit() -> None:
    """A quit in the middle of a playtest must not leave a browser behind.

    Ending the browser that runs lets the playtest behind it start its own, and
    the app's other exit work goes on for a while after this. So the door is
    closed first, then whoever is just going through it is waited for."""
    global _closing
    _closing = True
    if _lock.acquire(timeout=2.0):
        _lock.release()
        stop_all(wait=False)


# On import, not with the first browser: that one may be starting as the app quits.
atexit.register(_at_exit)
