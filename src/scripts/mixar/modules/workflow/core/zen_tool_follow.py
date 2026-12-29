# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Zen's Move / Rotate / Scale choice follows the user between contexts.

Blender keeps one active tool per workspace AND per interaction mode, and
every new pair starts on Select Box. With the stock toolbar that is visible:
the highlighted button changes. Zen Mode shows only three transform buttons
and no mode selector, so a user with Move on who presses Tab, or flips to
Engine Mode, sees the transform gizmo vanish with nothing on screen saying
why (the Edit Mode / Layout tool is Select Box, which has no gizmo).

So a transform tool is carried along: when a window's workspace or mode
changes and Zen Mode is on either side of the change, the transform tool
that was active before is activated in the new context too. Changes between
two Engine workspaces, or between modes inside one, stay Blender's own.

Only a transform tool is carried, never the lack of one, and only into the
modes whose toolbar is a tool set the user picks from (Object, Edit, Pose).
Sculpt and the paint modes are left alone: their active tool is the brush.

Fed from the tool strip's draw, like `zen_tool_toggle`: that is the one
place that sees every tool, mode and workspace change however it was made
(a click, a keymap, undo stepping back over a mode switch, a script). The
draw only decides; the caller activates the tool outside the draw.

State is per window: two windows on different workspaces each follow their
own changes instead of syncing tools with each other on every redraw.
"""

from ..constants import BASIC_WORKSPACE_NAME, ZEN_TRANSFORM_TOOL_IDS

#: window key -> (workspace name, mode, active tool idname) at the last draw.
_seen = {}


def _carries_into(mode) -> bool:
    return mode in {"OBJECT", "POSE"} or str(mode).startswith("EDIT_")


def follow_target(window_key, workspace_name, mode, active_idname, resolves=None):
    """The transform tool to activate in this context, or None.

    Call with what the strip is about to draw. ``resolves`` is an optional
    predicate on a tool idname, to skip a tool the new mode does not have.
    """
    previous = _seen.get(window_key)
    _seen[window_key] = (workspace_name, mode, active_idname)
    if previous is None:
        return None
    previous_workspace, previous_mode, previous_idname = previous
    if (previous_workspace, previous_mode) == (workspace_name, mode):
        return None  # the user's own tool change, or no change at all
    if BASIC_WORKSPACE_NAME not in (previous_workspace, workspace_name):
        return None
    if previous_idname not in ZEN_TRANSFORM_TOOL_IDS or previous_idname == active_idname:
        return None
    if not _carries_into(mode):
        return None
    if resolves is not None and not resolves(previous_idname):
        return None
    # Recorded as active already, so the redraw between this decision and the
    # activation is not read as the user switching back.
    _seen[window_key] = (workspace_name, mode, previous_idname)
    return previous_idname


def forget():
    """Drop every window's record (file load, unregister)."""
    _seen.clear()
