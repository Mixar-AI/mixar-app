# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


"""Temporary activation for paint tools without changing unrelated objects."""

import bpy

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)


def _selection_snapshot() -> tuple[str, list[str], str]:
    active = getattr(bpy.context, "active_object", None)
    return (
        getattr(active, "name", ""),
        [obj.name for obj in bpy.context.selected_objects],
        getattr(active, "mode", "OBJECT"),
    )


def _object_mode():
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")


def _restore_selection(snapshot: tuple[str, list[str], str]) -> None:
    active_name, selected_names, mode = snapshot
    try:
        _object_mode()
        objects = bpy.context.view_layer.objects
        wanted = set(selected_names)
        # Use the native selection list. Calling select_set for every object
        # both costs a scene traversal and can touch hidden, unrelated objects.
        for obj in bpy.context.selected_objects:
            if obj.name in wanted:
                wanted.discard(obj.name)
            else:
                obj.select_set(False)
        for name in wanted:
            obj = objects.get(name)
            if obj is not None:
                obj.select_set(True)
        active = objects.get(active_name) if active_name else None
        if objects.active != active:
            objects.active = active
        if active is not None and mode and mode != "OBJECT":
            bpy.ops.object.mode_set(mode=mode)
    except (AttributeError, ReferenceError, RuntimeError):
        logger.debug("Could not fully restore the paint selection", exc_info=True)


def _activate_object(obj) -> None:
    _object_mode()
    for current in bpy.context.selected_objects:
        if current != obj:
            current.select_set(False)
    if not obj.select_get():
        obj.select_set(True)
    if bpy.context.view_layer.objects.active != obj:
        bpy.context.view_layer.objects.active = obj
