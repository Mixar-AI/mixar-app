# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lazy, main-thread-only summaries for UI drawing. Never use for execution.

Only plain Python values survive a draw. wm_event_do_notifiers clears the
validity marker before the next paint when the underlying data changes.
The marker lives on the runtime WM, so a new document starts cold.
"""

from typing import NamedTuple

import bpy

_VALID = "mixar_ui_lists_valid"
_cache = {}


def cached_rows(slot, key, build):
    """One entry per consumer. A context change replaces the previous result."""
    wm = bpy.context.window_manager
    if wm is None or bpy.app.background:
        return build()
    if wm.get(_VALID) != 1:
        _cache.clear()
        wm[_VALID] = 1
    entry = _cache.get(slot)
    if entry is None or entry[0] != key:
        entry = _cache[slot] = (key, build())
    return entry[1]


def image_rows(slot, build):
    # Also catch additions/removals in the same event before notifiers run.
    return cached_rows(slot, (len(bpy.data.images), bpy.app.translations.locale), build)


class MeshSelection(NamedTuple):
    count: int
    faces: int
    missing_uv: int
    first_name: str


def mesh_selection(context):
    """Selection is specific to a view layer and a local-view space."""
    def collect():
        count = faces = missing = 0
        first = ""
        for obj in context.selected_objects:
            if obj.type != 'MESH':
                continue
            if not count:
                first = obj.name
            count += 1
            data = obj.data
            if data:
                faces += len(data.polygons)
                missing += not data.uv_layers
        return MeshSelection(count, faces, missing, first)

    if not getattr(context, "area", None) or not getattr(context, "view_layer", None):
        return collect()
    key = (context.scene.session_uid, context.view_layer.as_pointer(), context.area.as_pointer(),
           context.mode)
    return cached_rows("selection", key, collect)
