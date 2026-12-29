# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Who the player is: one entity, tagged ``player`` and named by the document.

Or nobody: ``"player": false`` says the game has no player body (a shooting
gallery, a point-and-click). Only ``False`` does; a missing player is a fault."""

from __future__ import annotations

from .document import patch_document
from .entities import merged, read_entity, write_entity

PLAYER_TAG = "player"


def has_no_player(document: dict) -> bool:
    """Whether the game is meant to have none (``"player": false``)."""
    return document.get("player") is False


def pick_player(document: dict, entities: dict) -> str | None:
    """The player's id: the document's when it exists, else the entity tagged
    ``player``, else the only one with player controls. ``entities``: id ->
    entity data. An object renamed since is found by its tag. None when the
    game has none, whatever is tagged."""
    if has_no_player(document):
        return None
    named = document.get("player")
    if named and named in entities:
        return named
    tagged = [name for name, data in entities.items() if PLAYER_TAG in data.get("tags", ())]
    if tagged:
        return tagged[0]
    driven = [name for name, data in entities.items()
              for kind in ("vehicle", "character")
              if kind in data["components"]
              and (data["components"][kind] or {}).get("controls", "player") == "player"]
    return driven[0] if len(driven) == 1 else None


def shown_player(document: dict, entities: dict) -> str | bool | None:
    """For the agent: the player's name, False for a game that has none, None
    when one is missing."""
    return False if has_no_player(document) else pick_player(document, entities)


def make_player(scene, obj) -> list:
    """Make ``obj`` the one player; returns warnings about whom it replaced.
    A game that had none (``"player": false``) has one from now on."""
    warnings = []
    for other in scene.objects:
        if other == obj:
            continue
        data = read_entity(other)
        if PLAYER_TAG not in data["tags"]:
            continue
        data["tags"].remove(PLAYER_TAG)
        for kind in ("vehicle", "character"):
            if kind in data["components"]:
                data["components"][kind]["controls"] = "none"
        write_entity(other, data)
        warnings.append(f"'{other.name}' was the player; '{obj.name}' is now, and '{other.name}' has no controls.")
    write_entity(obj, merged(read_entity(obj), tags=[PLAYER_TAG]))
    patch_document(scene, {"player": obj.name})
    return warnings
