# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Requests that only the user may cause, refused to agent scripts.

A game share is public: the user approves each one in the app
(``game_engine/core/approvals.py``), and the upload that follows runs on a
thread of Mixar's own. A script that builds the same request by hand would skip
that question, so ``HTTPClient`` asks here before every request it sends.

It asks who is on the calling thread's stack, so it covers a script's own use of
the client, not a request a script assembles without it.
"""

from __future__ import annotations

from urllib.parse import unquote

from mixar.config.agent_guard import called_from_agent_script
from mixar.config.logging_config import get_logger

from .exceptions import UserOnlyRequestError

_logger = get_logger(__name__)

USER_ONLY_ROUTES = ("game-shares",)
_READS = frozenset({"GET", "HEAD", "OPTIONS"})


def _user_only_route(url: str) -> str:
    """The route ``url`` names, however it is spelled; "" for any other."""
    text, previous = url, ""
    while text != previous:
        text, previous = unquote(text), text
    return next((route for route in USER_ONLY_ROUTES if route in text.lower()), "")


def refuse_agent_write(method, url: str) -> None:
    """Raise ``UserOnlyRequestError`` when an agent script would change a game share."""
    route = _user_only_route(url)
    if not route or (type(method) is str and method.upper() in _READS) or not called_from_agent_script():
        return
    _logger.warning("refused an agent script's own request to %s", route)
    raise UserOnlyRequestError(
        "Only the user can publish a game or take it offline. Ask with start_game_publish or unpublish_game.")
