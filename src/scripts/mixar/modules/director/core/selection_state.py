# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The object selection a directing session borrows and hands back."""

from __future__ import annotations


def selection_names(context):
    """Names of the selected objects and of the active one, or None.

    Names rather than references: an undo during the session can free and
    recreate every object (see `viewport._live_id`).
    """
    objects = getattr(getattr(context, "view_layer", None), "objects", None)
    if objects is None:
        return None
    try:
        active = objects.active
        return {
            "active": active.name if active is not None else "",
            "selected": [obj.name for obj in objects if obj.select_get()],
        }
    except (AttributeError, RuntimeError, ReferenceError):
        return None


def restore_selection(context, selection) -> None:
    """Hand the selection back to what it was before the session.

    Cinema Mode selects the directed camera (`select_camera_object`) so its
    gizmos and transform hotkeys follow the shot. Left that way on Finish,
    the object the user was working on is deselected and the transform gizmo
    sits on a camera that is usually out of view.
    """
    objects = getattr(getattr(context, "view_layer", None), "objects", None)
    if objects is None or not selection:
        return
    selected = set(selection.get("selected", ()))
    try:
        for obj in objects:
            obj.select_set(obj.name in selected)
        objects.active = objects.get(selection.get("active", ""))
    except (AttributeError, RuntimeError, ReferenceError):
        # An object that left the view layer meanwhile; whatever was restored
        # so far stands.
        pass
