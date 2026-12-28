# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Agent API: play the build locally, by the user or by the agent.

Called on the main thread; each function returns at once. Building is the
build module's; serving, the browser and the playtest itself run on worker
threads (``preview_server``, ``playtest``). Only this file touches ``bpy``:
to open the user's browser, and for the timer that does so for a worker.
"""

from __future__ import annotations

import functools
import json
import os
import queue
import secrets
from typing import Any, Dict, Tuple

import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_

from . import browser as _browser
from . import play_ready, preview_server
from .playtest import MAX_FRAMES, PlaytestFailure, PlaytestRunner
from .playtest_steps import StepError, normalise

__all__ = ["preview_game", "stop_preview", "start_playtest", "playtest_status", "playtest_frame"]

logger = get_logger(__name__)

RENDERING = n_("Blender is rendering or baking. Play the game when it has finished.")
_CAPTURE = {True: "end", "end": "end", "steps": "steps", False: "", None: "", "none": ""}
_BROWSERS = ("auto", "headless", "tab")
_PUMP_SECONDS = 0.25
_MAX_MANIFEST = 8 * 1024 * 1024

_tab_requests: "queue.SimpleQueue[str]" = queue.SimpleQueue()
_runner = PlaytestRunner(preview_server.get_server(), _tab_requests.put)
# A background worker has no window and no timers: only a browser of our own.
_unattended_runner = PlaytestRunner(preview_server.get_server(), None)


def _answers(function):
    """The agent always gets a dict, and never a path or a traceback in it."""
    @functools.wraps(function)
    def wrapper(*args, **kwargs) -> Dict[str, Any]:
        try:
            return function(*args, **kwargs)
        except (StepError, PlaytestFailure) as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            logger.exception("%s failed", function.__name__)
            return {"ok": False, "error": f"{function.__name__} failed ({exc.__class__.__name__})"}
    return wrapper


@_answers
def preview_game(open_browser: bool = True) -> Dict[str, Any]:
    """Build if needed, serve the game on this computer and open it in the user's browser.

    ``{ok, url, build_id, opened}``. The address stays the same while the
    preview runs: after another build, reloading the page plays the new game.
    """
    build, result = _ensure_build()
    if build is None:
        return result
    handle = preview_server.start(build.folder)
    opened = bool(open_browser) and not _unattended() and _open_url(
        f"{handle.url}?mxbridge=tab-{secrets.token_hex(6)}")
    play_ready.previewed(build.title)
    return {"ok": True, "url": handle.url, "build_id": build.build_id, "opened": opened}


@_answers
def stop_preview() -> Dict[str, Any]:
    """Stop the preview server, any playtest and its browser. ``{ok, was_running}``"""
    playtests = _cancel_playtests()
    return {"ok": True, "was_running": preview_server.stop() or bool(playtests)}


@_answers
def start_playtest(steps: Any = None, capture: Any = True, browser: str = "auto") -> Dict[str, Any]:
    """Play the build and report what happened: ``{ok, playtest_id}`` at once.

    ``steps``: ``[{"set": {"throttle": 1}, "seconds": 3}, ...]``; an input stays
    as it was set until a later step changes it (null lets go). So does a step's
    ``"aim"``: an entity's name, which is followed as it moves, or a place in
    the view ``[x, y]``, -1 to 1 each way. ``capture``: true for a picture at
    the end, "steps" for one after each step, false for none. ``browser``:
    "auto", "headless" (one nobody sees) or "tab" (the user's preview tab).
    Poll ``playtest_status``.
    """
    normalise(steps)  # refuse a bad shape before a build is spent on it
    if not isinstance(capture, (bool, str, type(None))) or capture not in _CAPTURE:
        return {"ok": False, "error": "capture must be true, false, \"end\" or \"steps\""}
    if browser not in _BROWSERS:
        return {"ok": False, "error": "browser must be \"auto\", \"headless\" or \"tab\""}
    build, result = _ensure_build()
    if build is None:
        return result
    actions, entity_defs = _from_manifest(build.folder)
    clean, warnings = normalise(steps, actions, entity_defs)
    if _CAPTURE[capture] == "steps" and len(clean) > MAX_FRAMES:
        warnings.append(f"At most {MAX_FRAMES} pictures are taken, spread over the steps")
    preview_server.start(build.folder)
    unattended = _unattended()
    runner = _unattended_runner if unattended else _runner
    test = runner.begin(build.folder, clean, _CAPTURE[capture], browser, warnings, entity_defs)
    if not unattended:
        _ensure_pump()
    answer = {"ok": True, "playtest_id": test.id, "build_id": build.build_id}
    if warnings:
        answer["warnings"] = warnings
    return answer


@_answers
def playtest_status(playtest_id: str) -> Dict[str, Any]:
    """``{ok, status: starting|running|done|failed, result}``; read ``result.summary`` first.

    A failed playtest has ``error``, and ``result`` holds whatever was seen
    before it failed (the page's own errors above all).
    """
    test = _find(playtest_id)
    if test is None:
        return {"ok": False, "error": "There is no playtest with that id"}
    return {"ok": True, **test.report()}


@_answers
def playtest_frame(playtest_id: str, name: str = "end") -> Dict[str, Any]:
    """One picture of a playtest: ``{ok, mime, base64, width, height, at}``."""
    test = _find(playtest_id)
    if test is None:
        return {"ok": False, "error": "There is no playtest with that id"}
    shot = test.frame(str(name))
    if shot is None:
        return {"ok": False, "error": "That playtest has no picture with that name; result.frames lists them"}
    return {"ok": True, **{key: shot.get(key) for key in ("mime", "base64", "width", "height", "at")}}


# --- For the rest of the module, not for the agent
def preview_state() -> Dict[str, Any]:
    """``{running, url}`` for ``game_status``."""
    handle = preview_server.current()
    return {"running": handle is not None, "url": handle.url if handle is not None else None}


def shutdown(app_exit: bool = False) -> None:
    """End everything this area started. Safe at exit: ``bpy`` is not touched then."""
    _cancel_playtests()
    preview_server.stop()
    _browser.stop_all(wait=False)
    if not app_exit and bpy.app.timers.is_registered(_pump):
        bpy.app.timers.unregister(_pump)


# --- Internals (main thread)
def _find(playtest_id: Any):
    return _runner.get(str(playtest_id)) or _unattended_runner.get(str(playtest_id))


def _cancel_playtests() -> int:
    count = _runner.cancel_all() + _unattended_runner.cancel_all()
    while True:  # a tab one of them asked for, that ``_pump`` has not opened yet; none asks any more
        try:
            _tab_requests.get_nowait()
        except queue.Empty:
            return count


def _unattended() -> bool:
    return bool(bpy.app.background)


def _ensure_build() -> Tuple[Any, Dict[str, Any]]:
    from mixar.modules.common.render_coordinator import core as render_slot

    # The executor refuses an agent's script here (``render_gate``); a click on
    # Play is not one. An export edits what the render's thread is reading.
    if render_slot.busy():
        return None, {"ok": False, "error": RENDERING, "error_code": "render_in_progress"}
    from . import build  # its exporter is heavy, and only needed now

    info, result = build.ensure()
    if info is None:
        result = dict(result or {})
        result["ok"] = False
        result.setdefault("error", "The game could not be built")
    return info, result


def _from_manifest(folder: str) -> Tuple[list, Dict[str, Any]]:
    """The game's own action names, and each entity's components (for the summary)."""
    path = os.path.join(folder, "game.json")
    try:
        if os.path.getsize(path) > _MAX_MANIFEST:
            return [], {}
        with open(path, encoding="utf-8") as handle:
            manifest = json.load(handle)
        actions = (manifest.get("input") or {}).get("actions") or {}
        entities = {entity["id"]: entity.get("components") or {}
                    for entity in manifest.get("entities") or [] if entity.get("id")}
        return list(actions), entities
    except (OSError, ValueError, AttributeError, TypeError):
        return [], {}


def _open_url(url: str) -> bool:
    try:
        # Blender's opener: ``webbrowser.open`` fails silently in the embedded Python.
        return bpy.ops.wm.url_open(url=url) == {'FINISHED'}
    except Exception as exc:  # noqa: BLE001 - the address is still in the answer
        logger.warning("Could not open the browser: %s", exc.__class__.__name__)
        return False


def _pump():
    """Open the browser for a worker that asked; ends with the last playtest."""
    while True:
        try:
            url = _tab_requests.get_nowait()
        except queue.Empty:
            return _PUMP_SECONDS if _runner.busy() else None
        _open_url(url)


def _ensure_pump() -> None:
    if not bpy.app.timers.is_registered(_pump):
        bpy.app.timers.register(_pump, first_interval=_PUMP_SECONDS, persistent=True)
