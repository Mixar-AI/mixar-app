# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Agent API: build the game, and hand the user the build as a zip."""

from __future__ import annotations

import os

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_, rpt_

from . import build as _build
from . import bundle
from .params import GameError, agent_function
from .threads import start_daemon_thread

__all__ = ["build_game", "export_game_zip"]

_logger = get_logger(__name__)
_FOLDER = "downloads"
_POLL_SECONDS = 0.5
_writing: set = set()  # the zips being written; the timer runs as long as there are any
_written: list = []  # (title, error) of each finished one, from its thread to the timer


@agent_function
def build_game() -> dict:
    """Export the scene and assemble the playable build, always afresh.

    ``{ok, build_id, title, player, files, bytes, entities, scene, scripts,
    warnings}``; when the game is not valid ``{ok: False, error, errors,
    warnings}``.
    """
    return _build.build()


@agent_function
def export_game_zip() -> dict:
    """Write the build as a zip to the user's Downloads (building it first when
    it is out of date): ``{ok, file, folder, status}``. ``status`` is
    ``writing``: it is finished in the background, and the user is told when it
    is there (``done`` in a process without a window, which waits for it).
    Unzipped, the folder plays from any static web host."""
    import bpy

    from mixar.modules.space_mixie_chat.core.agent_export import resolve_export_folder

    info, result = _build.ensure()
    if info is None:
        return result
    folder = resolve_export_folder(_FOLDER)  # reads preferences: main thread
    os.makedirs(folder, exist_ok=True)
    target = _free_name(folder, info.title)
    answer = {"file": os.path.basename(target), "folder": _FOLDER, "build_id": info.build_id}
    if bpy.app.background:  # nobody's window to hold up, and the process may end after this
        error = _write(info, target)
        if error:
            raise GameError(f"The zip could not be written to the {_FOLDER} folder ({error}).")
        return {**answer, "status": "done"}
    _writing.add(target)
    if not start_daemon_thread(_work, name="mixar-game-zip", args=(info, target)):
        _writing.discard(target)
        raise GameError("The zip could not be started; try again.")
    if not bpy.app.timers.is_registered(_tell):
        bpy.app.timers.register(_tell, first_interval=_POLL_SECONDS, persistent=True)
    return {**answer, "status": "writing", "note": "The user is told when the file is in Downloads."}


def _free_name(folder: str, title: str) -> str:
    """Neither on disk nor about to be."""
    from mixar.modules.space_mixie_chat.core.agent_export import _unique_path, safe_stem

    stem = safe_stem(title, ".zip")
    target, index = _unique_path(folder, stem, ".zip"), 2
    while target in _writing:
        target = _unique_path(folder, f"{stem}_{index}", ".zip")
        index += 1
    return target


def _write(info, target: str) -> str:
    """The kind of error, or "". Blocks: a large game takes seconds."""
    try:
        bundle.write_zip(info.folder, info.files, target)
    except Exception as exc:  # noqa: BLE001 - the caller says so
        _logger.warning("game zip failed: %s", type(exc).__name__)
        return type(exc).__name__
    return ""


def _work(info, target: str) -> None:
    _written.append((info.title, _write(info, target)))
    _writing.discard(target)


def _tell():
    """Main thread: tell the user of each finished zip; ends with the last one."""
    from mixar.modules.common.notifications.store import get_notification_store

    more = bool(_writing)  # asked first: one that ends right after is told by the next tick
    while _written:
        title, error = _written.pop(0)
        if error:
            get_notification_store().push("error", n_("Your game was not saved as a zip"), rpt_(
                "The file could not be written to your Downloads folder ({kind}).").format(kind=error))
        else:
            get_notification_store().push("success", rpt_("“{title}” is saved as a zip").format(title=title),
                                          n_("It is in your Downloads folder."))
    return _POLL_SECONDS if more else None
