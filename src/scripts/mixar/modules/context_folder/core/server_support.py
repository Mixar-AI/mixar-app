# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Whether the connected server knows the ``scene`` file kind.

A backend older than ``context_folder_scene_v1`` validates ``folder_context``
against a fixed list of kinds and drops the WHOLE snapshot when one entry
says ``scene``, so the agent would lose every attached folder. The manifest
therefore names ``.mixar`` / ``.blend`` files ``scene`` only for a server whose
handshake reply lists the capability, and ``other`` for any older one.

Set from each handshake reply (``socket_connection``); only an answering
server changes it, so an offline socket keeps the last answer.
"""

from ..constants import KIND_OTHER, KIND_SCENE, SCENE_CAPABILITY

_server_reads_scenes = False


def set_server_capabilities(capabilities) -> None:
    global _server_reads_scenes
    _server_reads_scenes = SCENE_CAPABILITY in (capabilities or ())


def server_reads_scenes() -> bool:
    return _server_reads_scenes


def for_server(folder: dict) -> dict:
    """``folder`` (one manifest entry) as the connected server can read it:
    unchanged for a server with the capability, else every ``scene`` file and
    count reported as ``other``."""
    if _server_reads_scenes:
        return folder
    files = folder.get("files")
    kinds = folder.get("kinds")
    if not (any(entry.get("kind") == KIND_SCENE for entry in files or ()) or KIND_SCENE in (kinds or {})):
        return folder
    folder = dict(folder)
    if files is not None:
        folder["files"] = [dict(entry, kind=KIND_OTHER) if entry.get("kind") == KIND_SCENE else entry
                           for entry in files]
    if kinds is not None:
        kinds = dict(kinds)
        scenes = kinds.pop(KIND_SCENE, 0)
        if scenes:
            kinds[KIND_OTHER] = kinds.get(KIND_OTHER, 0) + scenes
        folder["kinds"] = kinds
    return folder


def context_for_server(context):
    """A whole ``folder_context`` filtered as ``for_server`` does each folder:
    a turn re-sent after a reconnect may reach a different, older server."""
    if not isinstance(context, dict) or not isinstance(context.get("folders"), list):
        return context
    return dict(context, folders=[for_server(f) if isinstance(f, dict) else f for f in context["folders"]])
