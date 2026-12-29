# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Why a game cannot be played or published, for a person.

The engine's own reasons are written for the agent: they name its functions
and settings, and it needs them exactly. Somebody who pressed Play Game in
Browser can use none of that; what helps them is to ask Mixie. So a click gets
one of these sentences instead, chosen from the state of the scene and never
from the wording of the reason.
"""

from __future__ import annotations

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_

from .document import read_document, stored_document
from .entities import is_entity, read_entity
from .players import has_no_player, pick_player

_logger = get_logger(__name__)

NOT_A_GAME = n_("This scene is not a game yet. Ask Mixie to make it playable, for example: “Make this a game where I "
                "shoot the ducks.”")
NO_PLAYER = n_("The game is not ready: it has no player yet. Ask Mixie to finish it.")
UNFINISHED = n_("The game is not ready: something in it still has to be fixed. Ask Mixie to finish it.")
NO_ENGINE = n_("The game engine's files are missing or damaged. Reinstall or update Mixar.")
WENT_WRONG = n_("Something went wrong while the game was being made. Ask Mixie to look into it.")


def why(scene, result: dict) -> str:
    """The sentence for a failed ``build.ensure`` or ``preview_game``, still to
    be translated (``rpt_``). Never raises."""
    _logger.info("the game cannot be played: %s", (result or {}).get("error"))
    try:
        return _why(scene, result or {})
    except Exception as exc:  # noqa: BLE001 - the user gets a sentence whatever the scene holds
        _logger.warning("no reason found for a game that cannot be played: %s", type(exc).__name__)
        return WENT_WRONG


def _why(scene, result: dict) -> str:
    entities = {obj.name: data for obj in scene.objects if is_entity(data := read_entity(obj))}
    if not entities and not stored_document(scene):
        return NOT_A_GAME
    if result.get("errors"):
        document = read_document(scene)
        missing = not has_no_player(document) and pick_player(document, entities) is None
        return NO_PLAYER if missing else UNFINISHED
    return WENT_WRONG if _engine_is_whole() else NO_ENGINE


def _engine_is_whole() -> bool:
    from . import bundle
    from .params import GameError

    try:
        bundle.load_runtime(bundle.runtime_directory())
    except GameError:
        return False
    return True
