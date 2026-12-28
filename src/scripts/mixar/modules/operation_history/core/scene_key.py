# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Persistent per-scene operation-history id.

The operation log is a property of the *scene*, not of any single chat session — a scene
outlives sessions, and the most valuable manual edits happen before the user ever talks to
the agent. We therefore key all capture + reads by a stable id stored on the scene
(``scene.mixar_op_history_id``, saved in the .blend), assigned lazily on first use.

Undo restores the scene datablock, so an undo past the step that assigned the id blanks
the property. To preserve the same history folder across walks, ids handed out in
this process are remembered by the scene's ``session_uid`` and
written back when the property comes up empty. ``session_uid`` survives undo and rename
and is never reused within a session, so a new scene that takes a deleted tab's name
never inherits that tab's history. `forget_all` runs on file load.

Scene > Copy duplicates the property too. The scene already known by an id keeps it;
the copy gets its own, or both scenes would write to and read from one log.
Pure except for the lazy attribute assignment; no bpy import needed.
"""

import uuid

from ..constants import NO_SESSION, SCENE_HISTORY_ID_PROP

_remembered: dict = {}   # scene session_uid -> id handed out or seen in this process
_owners: dict = {}       # history id -> scene session_uid


def own_history_id(scene) -> str:
    """The id ``scene`` already has, or ``""``. Never one it was copied with."""
    uid = getattr(scene, "session_uid", None)
    current = getattr(scene, SCENE_HISTORY_ID_PROP, "") or ""
    copied = uid is not None and _owners.get(current, uid) != uid
    return current if current and not copied else _remembered.get(uid, "")


def get_scene_history_id(scene) -> str:
    """Return the scene's persistent history id, assigning one if absent.

    Returns NO_SESSION for a missing scene or if the property can't be written
    (e.g. the property isn't registered yet) — capture/read still functions, degraded.
    """
    if scene is None:
        return NO_SESSION
    uid = getattr(scene, "session_uid", None)
    history_id = own_history_id(scene) or uuid.uuid4().hex
    if getattr(scene, SCENE_HISTORY_ID_PROP, "") != history_id:
        try:
            setattr(scene, SCENE_HISTORY_ID_PROP, history_id)
        except Exception:
            return NO_SESSION
    if uid is not None:
        previous = _remembered.get(uid)
        if previous and previous != history_id:
            _owners.pop(previous, None)
        _remembered[uid] = history_id
        _owners[history_id] = uid
    return history_id


def remembered_id(scene) -> str:
    """The id remembered for ``scene`` in this process, or ``""``."""
    return _remembered.get(getattr(scene, "session_uid", None), "")


def forget_all() -> None:
    """Drop the remembered ids (a loaded file's scenes are new datablocks)."""
    _remembered.clear()
    _owners.clear()
