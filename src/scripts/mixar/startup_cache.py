# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Prepare cold Windows bytecode while the first viewport draws."""

from importlib.machinery import SourceFileLoader
from importlib.util import cache_from_source
import os
import sys
import threading


def _cold(files):
    # Some UI modules were already imported by bootstrap. A single cache
    # hit can be misleading even on the very first launch.
    for path in files[::max(1, len(files) // 4)]:
        try:
            if os.path.getmtime(cache_from_source(str(path))) < path.stat().st_mtime:
                return True
        except OSError:
            return True
    return False


def _warm(path, root):
    name = 'mixar.modules.' + '.'.join(path.relative_to(root).with_suffix('').parts)
    if name in sys.modules:
        return
    try:
        # Only compile using Python's normal atomic cache writer. Never exec,
        # register classes or touch bpy. The UI loader revalidates each file.
        SourceFileLoader(name, str(path)).get_code(name)
    except (OSError, ImportError, SyntaxError, ValueError):
        # The normal loader reports errors and retries in dependency order.
        pass


def _prepare(files, root, stop, position):
    if stop.is_set() or not _cold(files):
        return

    # These UI dependencies accounted for individual cold ticks over 100 ms
    # on Windows. Limit preparation to those import groups and the UI queue.
    tour = root / 'onboarding' / 'core' / 'tour'
    for folder in (root / 'addon_project', root / 'local_models' / 'core', tour, tour / 'overlays'):
        for path in folder.glob('*.py'):
            if stop.is_set():
                return
            _warm(path, root)

    for index, path in enumerate(files):
        if stop.is_set():
            return
        if index >= position():
            _warm(path, root)


def prepare(files, root, position):
    """Best effort only. Never wait on a worker or write to the install."""
    if sys.platform != 'win32' or not sys.pycache_prefix or sys.dont_write_bytecode or not files:
        return None
    from mixar.modules.common.utils.threads import submit_refresh

    stop = threading.Event()
    submit_refresh(_prepare, tuple(files), root, stop, position)
    return stop
