# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Only the user can approve a publish.

Publishing makes the user's work public, so an agent, a raw script and an MCP
client can only ask. The answer is the Publish button of the dialog that
``ui/operators/game_publish_ops.py`` opens from the toast, and ``approve`` is
the one door behind it. It refuses anyone but the user, whatever called it:

- an agent script anywhere on the stack (``config.agent_guard``);
- a ``--background`` process, which has no user;
- a click that could be an injected one (``wm_ui_control.cc``, which an MCP
  client drives). Three facts together, because an injected press can run the
  button after its owner is gone:

  - nobody owns the input now, and no injected event is still queued or being
    handled. Both are asked of the app, not only of Python's own bookkeeping,
    which a callback could clear;
  - no control session began since the dialog opened;
  - the user's own mouse or keyboard was used since the dialog opened. The app
    counts that itself (its generation), and an injected event never counts.

  When any of them cannot be read, the answer is no.

Sandboxed scripts cannot import this module, or any of the package but
``agent_api`` (``sandbox_denylist.ONE_DOOR_PACKAGES``), call the operators
(``USER_ONLY_OPS``), or inject input (``DENIED_ATTR_NAMES``).
"""

from __future__ import annotations

from typing import NamedTuple

from mixar.config.agent_guard import called_from_agent_script
from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_

from .publish_state import Publish, store

_logger = get_logger(__name__)

DRIVEN = n_("Another app is controlling Mixar. Press Publish yourself once it has finished.")


class NotTheUser(Exception):
    """The refusal, as an untranslated message for the user's screen."""


class InputMark(NamedTuple):
    """The app's input as it was when the dialog opened."""

    presses: int  # goes up with every real button, key or wheel, and when a control session ends
    session: object  # replaced when a control session begins; ownership.forget() keeps it


def mark_input() -> InputMark:
    """To take when the question is shown, and to give to ``approve``."""
    import bpy

    try:
        from mixar.modules.common.ui_control.core import ownership

        return InputMark(bpy.context.window_manager.mixar_ui_generation(), ownership._modal_baseline)
    except Exception as exc:  # noqa: BLE001 - as in check_user
        _logger.warning("publish question refused: input state unknown (%s)", type(exc).__name__)
        raise NotTheUser(DRIVEN) from exc


def _input_problem(opened: InputMark | None) -> str:
    """Why the click may not be the user's; "" when it can only be theirs."""
    import bpy

    from mixar.modules.common.ui_control.core import ownership

    if ownership.active():
        return "an app owns the input"
    if bpy.context.window_manager.mixar_ui_pending():
        return "an injected event is pending"
    if opened is None:
        return ""
    now = mark_input()
    if now.session is not opened.session:
        return "an app drove the input while the dialog was open"
    # Under --enable-event-simulate (tests) the app takes no real input, so it counts none.
    if now.presses == opened.presses and bpy.app.use_event_simulate is not True:
        return "no real press since the dialog opened"
    return ""


def check_user(opened: InputMark | None = None) -> None:
    """Raise ``NotTheUser`` unless a person at the app can be behind this call.

    ``opened`` is ``mark_input()`` from when the dialog was shown. Without it
    this only says whether the dialog may open."""
    import bpy

    if called_from_agent_script():
        raise NotTheUser(n_("Only you can approve a publish, not a script."))
    if bpy.app.background:
        raise NotTheUser(n_("A publish can only be approved in the Mixar window."))
    try:
        problem = _input_problem(opened)
    except Exception as exc:  # noqa: BLE001 - an unknown state is not the user
        problem = f"input state unknown ({type(exc).__name__})"
    if problem:
        _logger.warning("publish approval refused: %s", problem)
        raise NotTheUser(DRIVEN)


def approve(publish_id: str, opened: InputMark) -> Publish | None:
    """Take the waiting request, once; None when it expired or was answered."""
    if not isinstance(opened, InputMark):
        raise NotTheUser(DRIVEN)  # nobody was asked
    check_user(opened)
    return store.approve(publish_id)
