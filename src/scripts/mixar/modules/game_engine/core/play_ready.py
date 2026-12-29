# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Play game: the button the user gets once Mixie has made a game (main thread).

``build`` says what it built, the chat session says when a scene's turn or run
has settled. A good build of that work that is still what the scene would give
is offered once, in the scene's chat (``space_mixie_chat.core.game_notice``)
and in a toast, because the island is often collapsed by then.

A scene is remembered by its session id (``build``'s key), never as the active
one: the button plays the game of the scene that made it, whichever tab is open.
"""

from __future__ import annotations

import functools
import time
from contextlib import contextmanager, nullcontext

import bpy
from bpy.app.handlers import persistent

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_, rpt_
from mixar.modules.common.notifications.store import NotificationAction, get_notification_store

_logger = get_logger(__name__)

TOAST_ID = "mixar_game_ready"
FAILED_ID = "mixar_game_play_failed"  # its own, so that a reason never takes the button away
OPERATOR = "mixar.game_play_ready"
PRESS_GUARD_SECONDS = 1.0  # the second click of a double click opens no second tab

# scene key -> (build id, chat session id): built by the work now under way.
_pending: dict = {}
_offered = None  # the key of the scene the toast is about
_last_play = (None, 0.0)  # (scene key, when its game was last opened from a button)


# -- what was built, and when to say so ----------------------------------------------


def built(scene, result: dict) -> None:
    """``build`` finished, well or not. Only the last build of a turn counts."""
    try:
        scene = scene if scene is not None else bpy.context.scene
        key = _key(scene)
        if not result.get("ok"):
            _pending.pop(key, None)
        elif _working(scene) and not _held_by_an_app(scene):
            _ensure_handler()
            _pending[key] = (result["build_id"], _session_id(scene))
    except Exception as exc:  # noqa: BLE001 - a build is never lost over its button
        _logger.warning("the build is not offered to play: %s", exc)


def turn_settled(scene) -> None:
    """``scene`` has no turn and no open run any more. Looked at a moment later:
    the session is mid-change here, and the check reads the whole scene."""
    if _pending and _key(scene) in _pending and not bpy.app.timers.is_registered(_offer_settled):
        bpy.app.timers.register(_offer_settled, first_interval=0.0)


def _offer_settled() -> None:
    for key, (build_id, session_id) in list(_pending.items()):
        try:
            scene = _find(key)
            if scene is not None and _working(scene):
                continue  # a question, a worker of the run or the next turn: not done yet
            _pending.pop(key, None)
            if scene is not None and _session_id(scene) == session_id:  # else: New Chat, and its turn is gone
                with _in_a_window():  # as the build was: a timer has no window, and so not its view layer
                    _offer(scene, build_id)
        except Exception as exc:  # noqa: BLE001 - raising would lose the other scenes' offers
            _logger.warning("a finished game is not offered to play: %s", exc)


def _offer(scene, build_id: str) -> None:
    from mixar.modules.space_mixie_chat.constants import SessionState
    from mixar.modules.space_mixie_chat.core import game_notice
    from mixar.modules.space_mixie_chat.core.session import SessionManager

    from . import build

    info = build.current(scene)
    if SessionManager.get_state(scene) != SessionState.IDLE or info is None or info.build_id != build_id \
            or info.stale(scene):
        return
    game_notice.show(scene, info.title)
    show_toast(scene, info.title)


def previewed(title: str) -> None:
    """``preview_game`` worked. An AI app's work (the MCP bridge) has no chat
    turn to end, so its game is offered here, in the toast alone."""
    try:
        from mixar.config.agent_guard import called_from_agent_script

        scene = bpy.context.scene
        if called_from_agent_script() and _held_by_an_app(scene):
            show_toast(scene, title)
    except Exception as exc:  # noqa: BLE001 - the preview itself worked
        _logger.debug("no toast for a preview: %s", exc)


def show_toast(scene, title: str) -> None:
    global _offered
    _ensure_handler()
    _offered = _key(scene)
    get_notification_store().push(
        "success", rpt_("“{title}” is ready to play").format(title=title), n_("It opens in your web browser."),
        priority="high", id=TOAST_ID, ttl_ms=0,
        actions=[NotificationAction(label=n_("Play game"), operator=OPERATOR, style="primary")])


# -- playing -------------------------------------------------------------------------


def play(scene, window=None) -> dict:
    """Build ``scene``'s game if it changed and open it in the browser:
    ``{played, message, busy}``. ``message`` is for the user, translated: why it
    did not play, or where it runs when no browser opened. ``busy``: try later."""
    try:
        from .api_preview import preview_game
    except ImportError:
        return _answer(False, rpt_("The game preview is not available in this version"))
    if window is not None:
        window.cursor_modal_set('WAIT')  # the export takes seconds on a large scene
    try:
        with _in_scene(scene):
            result = preview_game()
    finally:
        if window is not None:
            window.cursor_modal_restore()
    if result.get("error_code") == "render_in_progress":
        return _answer(False, rpt_(result["error"]), busy=True)
    if not result.get("ok"):
        from . import plain_reason

        # ``error`` is written for the agent, in its own function names.
        return _answer(False, rpt_(plain_reason.why(scene, result)))
    if scene is not None and _key(scene) == _offered:
        _dismiss_toast()
    get_notification_store().dismiss(FAILED_ID)
    if result.get("opened"):
        return _answer(True, "")
    return _answer(True, rpt_("The game is running at {url}").format(url=result.get("url") or ""))


def _answer(played: bool, message: str, busy: bool = False) -> dict:
    return {"played": played, "message": message, "busy": busy}


def press(scene) -> None:
    """The chat's button. On the next tick, in the main window: an export must
    not run inside the island's click handler."""
    bpy.app.timers.register(functools.partial(_press_later, _key(scene)), first_interval=0.0)


def _press_later(key) -> None:
    try:
        _press(key)
    except Exception as exc:  # noqa: BLE001 - a timer has nobody to raise to
        _logger.warning("Play game failed: %s", exc)


def press_toast() -> bool:
    """The toast's button: the game of the scene it was shown for."""
    if _offered is None:
        return True  # the second click of a double click: the first one took the toast away
    return _press(_offered)


def _press(key) -> bool:
    """Play from a button. What went wrong is a toast: a report made from a
    timer reaches nobody."""
    global _last_play
    scene = _find(key)
    if scene is None:
        _dismiss_toast()
        _say("warning", n_("Your game could not be opened"), n_("The scene of this game is no longer open."))
        return False
    if _last_play[0] == key and time.monotonic() - _last_play[1] < PRESS_GUARD_SECONDS:
        return True
    with _in_a_window() as window:
        answer = play(scene, window)
    if answer["played"]:
        _last_play = (key, time.monotonic())
        if answer["message"]:
            _say("info", answer["message"])
        return True
    if key == _offered and not answer["busy"]:
        _dismiss_toast()  # "ready to play" is not true any more
    _say("warning", n_("Your game could not be opened"), answer["message"])
    return False


def _say(kind: str, title: str, body: str = "") -> None:
    get_notification_store().push(kind, title, body, priority="high", id=FAILED_ID)


def _dismiss_toast() -> None:
    global _offered
    _offered = None
    get_notification_store().dismiss(TOAST_ID)


# -- scenes and sessions ---------------------------------------------------------------


def _key(scene):
    return getattr(scene, "session_uid", None) or getattr(scene, "name", None)


def _find(key):
    return None if key is None else next((scene for scene in bpy.data.scenes if _key(scene) == key), None)


@contextmanager
def _in_a_window():
    """The first window (None in the background), as a toast's click borrows it."""
    window = next(iter(bpy.context.window_manager.windows), None)
    with nullcontext() if window is None else bpy.context.temp_override(window=window, screen=window.screen):
        yield window


def _in_scene(scene):
    """The build reads the context's scene and view layer."""
    if scene is None or scene == bpy.context.scene:
        return nullcontext()
    return bpy.context.temp_override(scene=scene)


def _session_id(scene) -> str:
    return getattr(scene, "mixie_session_id", "") or ""


def _working(scene) -> bool:
    """A turn is under way or waits for an answer, or workers of its run still build."""
    from mixar.modules.space_mixie_chat.core.session import SessionManager

    return SessionManager.get_state(scene) in SessionManager._ACTIVE_TURN_STATES or SessionManager.run_open(scene)


def _held_by_an_app(scene) -> bool:
    from mixar.modules.mcp_bridge.core import lease

    return lease.held(_session_id(scene))


@persistent
def on_load_pre(*_args) -> None:
    """Another file: the scenes these were about are gone."""
    _pending.clear()
    _dismiss_toast()
    get_notification_store().dismiss(FAILED_ID)


def _ensure_handler() -> None:
    """Idempotent; matched by module and name, so a reload never doubles it."""
    handlers = bpy.app.handlers.load_pre
    for existing in list(handlers):
        if (getattr(existing, "__module__", None), getattr(existing, "__name__", None)) == (__name__, "on_load_pre"):
            handlers.remove(existing)
    handlers.append(on_load_pre)
