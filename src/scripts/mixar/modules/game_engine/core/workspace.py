# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Where build folders live: ``<user datafiles>/mixar/games/<build id>``.

The base is resolved through ``bpy`` once, on the main thread (as
``local_models.core.paths``), so the pruning thread never touches it. Only
folders this module could have made are ever deleted.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import threading
import time

from mixar.config.logging_config import get_logger

from ..constants import BUILDS_SUBDIR, KEEP_BUILDS, PRUNE_MIN_AGE_SECONDS
from .threads import start_daemon_thread

_logger = get_logger(__name__)
_BUILD = re.compile(r"^build_[0-9a-f]{16}$")
_STAGING = re.compile(r"^\.staging_[0-9a-f]{16}$")

_base: str | None = None
_lock = threading.Lock()


def _default_base() -> str:
    try:
        import bpy

        path = bpy.utils.user_resource("DATAFILES", path=BUILDS_SUBDIR, create=True)
        if isinstance(path, str) and path:  # a test's fake returns a mock
            return path
    except Exception:  # noqa: BLE001 - fall back to a folder of our own
        pass
    return os.path.join(os.path.expanduser("~"), ".mixar", "games")


def base_dir() -> str:
    """The folder of builds. The first call must be on the main thread."""
    global _base
    with _lock:
        if _base is None:
            _base = _default_base()
        return _base


def set_base_dir(path: str | None) -> None:
    """Override the base (tests)."""
    global _base
    with _lock:
        _base = path


def make_staging() -> tuple[str, str]:
    """``(build id, empty folder to fill)``."""
    build_id = "build_" + secrets.token_hex(8)
    folder = os.path.join(base_dir(), ".staging_" + build_id[6:])
    os.makedirs(folder)
    return build_id, folder


def commit(build_id: str, staging: str) -> str:
    """Give a finished staging folder its name; returns the build folder."""
    folder = os.path.join(base_dir(), build_id)
    os.rename(staging, folder)
    return folder


def discard(staging: str) -> None:
    if _STAGING.match(os.path.basename(staging)):
        shutil.rmtree(staging, ignore_errors=True)


def prune(keep: set) -> list:
    """Delete old builds: all but ``keep``, the newest few and anything young
    enough to be still in use. Returns the names deleted. Any thread."""
    base, now, builds, doomed = base_dir(), time.time(), [], []
    try:
        entries = [entry for entry in os.scandir(base) if entry.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    for entry in entries:
        try:
            age = now - entry.stat().st_mtime
        except OSError:
            continue
        if _BUILD.match(entry.name):
            builds.append((age, entry))
        elif _STAGING.match(entry.name) and age > PRUNE_MIN_AGE_SECONDS:
            doomed.append(entry)
    builds.sort(key=lambda item: item[0])
    doomed += [entry for age, entry in builds[KEEP_BUILDS:]
               if age > PRUNE_MIN_AGE_SECONDS and entry.name not in keep]
    for entry in doomed:
        shutil.rmtree(entry.path, ignore_errors=True)
    return [entry.name for entry in doomed]


def prune_later(keep: set) -> None:
    base_dir()  # resolve here, on the main thread
    start_daemon_thread(prune, name="mixar-game-prune", args=(set(keep),))
