# SPDX-FileCopyrightText: 2024 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bounded material thumbnails. Only the main loop owns the Blender previews."""

import os
from functools import lru_cache, partial
from queue import Empty, SimpleQueue
from time import monotonic

import bpy
import bpy.utils.previews

from mixar.modules.common.api.core.worker_pool import HTTPWorkerPool
from ...procedural_materials.matgen_fetcher import write_cache

_preview_collection = None
_pool = None
_pending = set()
_ready = SimpleQueue()
_retry_after = {}
_TICK = 0.05
_BATCH_SECONDS = 0.004
_RETRY_SECONDS = 60


def get_preview_collection():
    global _preview_collection
    if _preview_collection is None:
        _preview_collection = bpy.utils.previews.new()
    return _preview_collection


@lru_cache(maxsize=1)
def _get_cache_dir() -> str:
    """Resolve Blender's data root once. Only workers create directories."""
    try:
        return bpy.utils.user_resource('DATAFILES', path='mixar/thumbnail_cache')
    except Exception:
        return os.path.join(os.path.expanduser("~"), ".mixar", "thumbnail_cache")


def _resolve(path, cache_file, url, refresh):
    if not refresh:
        for candidate in (path, cache_file):
            if candidate and os.path.isfile(candidate):
                return candidate, True
    if url:
        import requests

        response = requests.get(url, timeout=15)
        if response.status_code == 200 and response.content:
            write_cache(cache_file, response.content)
            return cache_file, False
    return None, False


def _submit(key, path, url, refresh=False):
    global _pool
    if _pool is None:
        _pool = HTTPWorkerPool(3, name="MixarThumbnail")
    cache_file = os.path.join(_get_cache_dir(), f"{key}.png")
    future = _pool.submit(partial(_resolve, path, cache_file, url, refresh))
    _pending.add(key)
    # Capture this collection's queue. A late completion after clear cannot
    # load a stale preview or discard a newer request for the same ID.
    ready = _ready
    future.add_done_callback(lambda done: ready.put((key, url, done)))


def _install(key, url, future):
    from_disk = False
    try:
        path, from_disk = future.result()
        if path:
            get_preview_collection().load(key, path, 'IMAGE')
            return True
    except Exception:
        if from_disk and url:
            # One fresh download can repair a truncated disk cache. Never
            # delete the user's local thumbnail or loop on a bad response.
            _submit(key, None, url, refresh=True)
            return False
    _retry_after[key] = monotonic() + _RETRY_SECONDS
    return False


def _drain():
    deadline = monotonic() + _BATCH_SECONDS
    changed = False
    while monotonic() < deadline:
        try:
            key, url, future = _ready.get_nowait()
        except Empty:
            break
        _pending.discard(key)
        changed |= _install(key, url, future)
    if changed:
        for window in bpy.context.window_manager.windows:
            if window.screen:
                for area in window.screen.areas:
                    if area.type in {'BAKING', 'MIXAR_LAYERS'}:
                        area.tag_redraw()
    return _TICK if _pending else None


def load_material_preview(material) -> int:
    """Return an existing icon or queue one lookup per material, even across redraws."""
    key = material.material_id
    pcoll = get_preview_collection()
    if key in pcoll:
        return pcoll[key].icon_id
    if key in _pending or _retry_after.get(key, 0) > monotonic():
        return 0
    _retry_after.pop(key, None)
    start = not _pending
    _submit(key, material.thumbnail_path, material.thumbnail_url)
    if start:
        bpy.app.timers.register(_drain, first_interval=_TICK, persistent=True)
    return 0


def clear_previews():
    """Cancel queued I/O and release the collection without waiting on the network."""
    global _preview_collection, _pool, _ready
    if bpy.app.timers.is_registered(_drain):
        bpy.app.timers.unregister(_drain)
    if _pool is not None:
        _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None
    _ready = SimpleQueue()
    _pending.clear()
    _retry_after.clear()
    _get_cache_dir.cache_clear()
    if _preview_collection is not None:
        bpy.utils.previews.remove(_preview_collection)
        _preview_collection = None


def register():
    """The preview collection and workers start on demand."""


def unregister():
    clear_previews()
