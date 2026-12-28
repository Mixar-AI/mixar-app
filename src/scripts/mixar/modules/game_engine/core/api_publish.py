# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Agent API: ask to publish the game, follow it, take it down.

Nothing here can publish by itself: ``start_game_publish`` puts a question on
the user's screen, and only the user's own click on it starts the upload
(``approvals``). Sandboxed scripts import this module, so it holds no name
that would let them past that: the internals are imported inside functions.
"""

from __future__ import annotations

import sys

from .params import agent_function, failure, flag

__all__ = ["start_game_publish", "game_publish_status", "unpublish_game"]


def _account_problem() -> dict | None:
    """From what the window shows of the sign-in. The token itself is in the
    system's credential store, which only a worker may read (the upload does)."""
    import bpy

    from mixar.modules.auth.core.guest import is_guest

    wm = bpy.context.window_manager
    expired = getattr(wm, "mixie_chat_session_expired", False)
    if getattr(wm, "mixie_chat_is_logged_in", False) and not expired and not is_guest():
        return None
    checking = sys.modules.get("mixar.modules.space_mixie_chat.ui.operators.auth_ops")
    if getattr(checking, "_auth_check_started", False) and not expired and not is_guest():
        # Opening a file starts that over.
        return failure("Mixar is still checking the user's sign-in. Try again in a few seconds.",
                       error_code="not_ready")
    return failure("The user is not signed in to Mixar. Publishing a game needs an account: ask them to sign in, "
                   "then publish again.", error_code="login_required")


def _busy() -> dict:
    return failure("Another publish is still uploading. Wait for it to end (game_publish_status), then try again.",
                   error_code="publish_running")


@agent_function
def start_game_publish(title=None, update_existing=True) -> dict:
    """Build if needed, then ask the user to approve publishing the game.

    ``{ok, publish_id, status: "awaiting_user_approval", title, updates_existing}``.
    ``update_existing`` replaces the version behind the link this scene already
    has; without one, or with false, the game gets a new link."""
    import bpy

    from . import build, publish_job
    from .publish_api import valid_share_id
    from .publish_state import TITLE_LIMIT, store

    if bpy.app.background:
        return failure("Publishing needs the user at the Mixar window; this process has none.", error_code="no_window")
    problem = _account_problem()
    if problem:
        return problem
    if store.running():
        return _busy()
    scene = bpy.context.scene
    # Before the question, so that the user is never asked about a game that
    # does not build, and a click on Publish has nothing to wait for.
    info, result = build.ensure(scene)
    if info is None:
        return {**result, "ok": False, "error": result.get("error") or "The build failed.",
                "error_code": "build_failed"}
    title = (" ".join(str(title or "").split()) or info.title)[:TITLE_LIMIT].strip()
    share_id = valid_share_id(publish_job.record_of(scene).get("share_id")) if flag(update_existing, True) else ""
    publish = publish_job.ask(title, scene, share_id)
    if publish is None:
        return _busy()
    return {"publish_id": publish.publish_id, "status": publish.status, "title": publish.title,
            "updates_existing": bool(share_id),
            "note": "Nothing is public yet. The user must press Publish in the Mixar window within 10 minutes."}


@agent_function
def game_publish_status(publish_id="") -> dict:
    """``{ok, publish_id, status, progress, url, error, error_code, title}``.

    ``status``: ``awaiting_user_approval``, ``uploading``, ``publishing``, then
    ``ready`` (the only success), ``failed``, ``cancelled`` or ``expired``.
    Without an id: the latest publish of this session."""
    from .publish_state import store

    publish = store.get(str(publish_id)) if publish_id else store.latest()
    if publish is None:
        return failure("There is no such publish in this session.", error_code="unknown_publish")
    return {"publish_id": publish.publish_id, "status": publish.status, "progress": round(publish.progress, 3),
            "url": publish.url, "error": publish.error, "error_code": publish.error_code, "title": publish.title}


@agent_function
def unpublish_game() -> dict:
    """Take this scene's published game offline: ``{ok, status}``.

    ``unpublishing`` while the request runs in the background; call it again
    to learn how it went (``offline`` once done)."""
    import bpy

    from . import publish_job
    from .publish_api import valid_share_id
    from .publish_state import store

    scene = bpy.context.scene
    if store.running():
        return _busy()
    share_id = valid_share_id(publish_job.record_of(scene).get("share_id"))
    if not share_id:
        if publish_job.was_taken_offline(scene):
            return {"status": "offline"}
        return failure("This scene has no published game.", error_code="not_published")
    problem = _account_problem()
    if problem:
        return problem
    removal = publish_job.remove(scene, share_id)
    if removal["error"]:
        return failure(removal["error"], error_code=removal["error_code"])
    return {"status": "unpublishing"}
