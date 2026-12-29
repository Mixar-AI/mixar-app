# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The chat's side of Play game (``game_engine.core.play_ready``): the notice
under the reply that made a game, with the one button that opens it.

A local notice, so feedback and steps stay on Mixie's own reply. One per scene:
the button always plays the scene's current game, so an older one says nothing
new. The bubble lives in the scene's transcript, and with it survives the
island collapsing, a tab switch and a saved file. Main thread only."""

from __future__ import annotations

import uuid

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import iface_, rpt_

from ..constants import PLAY_NOTICE_PREFIX
from .message_helpers import add_agent_message
from .ui_utils import bump_layout_epoch, redraw_chat_areas

logger = get_logger(__name__)

ACTION_PLAY = "play_game"


def turn_settled(scene) -> None:
    """``scene`` has neither a turn nor an open run (`session.SessionManager`, on
    every such change). Never raises: the state change must land."""
    try:
        from mixar.modules.game_engine.core import play_ready
        play_ready.turn_settled(scene)
    except Exception as exc:  # noqa: BLE001
        logger.debug("play notice skipped: %s", exc)


def show(scene, title: str) -> None:
    messages = scene.mixie_chat_messages
    for index in reversed(range(len(messages))):
        if is_play_notice(messages[index].bubble_id):
            messages.remove(index)
    add_agent_message(scene, rpt_("“{title}” is ready to play.").format(title=title), local_notice=True)
    notice = messages[len(messages) - 1]
    notice.bubble_id = PLAY_NOTICE_PREFIX + uuid.uuid4().hex
    action = notice.action_items.add()
    action.label, action.value, action.style = iface_("Play game"), ACTION_PLAY, 'PRIMARY'
    bump_layout_epoch(scene)  # one out, one in: the count alone would keep the old layout
    redraw_chat_areas()


def is_play_notice(bubble_id: str) -> bool:
    return (bubble_id or "").startswith(PLAY_NOTICE_PREFIX)


def pressed(scene) -> None:
    """The button in ``scene``'s own transcript."""
    from mixar.modules.game_engine.core import play_ready
    play_ready.press(scene)
