# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Zen's transform tool follows the user into a new mode or workspace.

Blender keeps one active tool per workspace and per mode, each starting on
Select Box. Zen Mode shows three transform buttons and no mode selector, so
with Move on, pressing Tab or flipping to Engine Mode made the gizmo vanish
with nothing on screen saying why. The decision is pinned here without a
live Blender; the strip's draw feeds it and activates the answer.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "src" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

sys.modules.setdefault("bpy.utils.previews", MagicMock(name="bpy.utils.previews"))

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

from mixar.modules.workflow import constants
from mixar.modules.workflow.core import zen_tool_follow as FOLLOW

HEADER_SRC = (
    SCRIPTS / "mixar" / "modules" / "workflow" / "ui" / "headers" /
    "view3d_header_filter.py"
).read_text(encoding="utf-8")

ZEN = constants.BASIC_WORKSPACE_NAME
LAYOUT = constants.PRO_DEFAULT_WORKSPACE_NAME
MOVE, ROTATE, SCALE = constants.ZEN_TRANSFORM_TOOL_IDS
SELECT = "builtin.select_box"
WINDOW = 1


@pytest.fixture(autouse=True)
def _fresh():
    FOLLOW.forget()
    yield
    FOLLOW.forget()


def test_the_first_draw_of_a_window_carries_nothing():
    assert FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", SELECT) is None


def test_move_follows_into_edit_mode_in_zen():
    """The reported loss: Move on, Tab, and the gizmo was gone."""
    FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", MOVE)
    assert FOLLOW.follow_target(WINDOW, ZEN, "EDIT_MESH", SELECT) == MOVE


def test_every_transform_tool_follows_back_out_of_edit_mode():
    for tool in (MOVE, ROTATE, SCALE):
        FOLLOW.forget()
        FOLLOW.follow_target(WINDOW, ZEN, "EDIT_MESH", tool)
        assert FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", SELECT) == tool


def test_move_follows_from_zen_into_engine_and_back():
    FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", MOVE)
    assert FOLLOW.follow_target(WINDOW, LAYOUT, "OBJECT", SELECT) == MOVE
    FOLLOW.forget()
    FOLLOW.follow_target(WINDOW, LAYOUT, "OBJECT", ROTATE)
    assert FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", SELECT) == ROTATE


def test_changes_inside_engine_mode_stay_blenders_own():
    """Per-mode and per-workspace tools are stock Blender; only a change with
    Zen Mode on one side is touched."""
    FOLLOW.follow_target(WINDOW, LAYOUT, "OBJECT", MOVE)
    assert FOLLOW.follow_target(WINDOW, LAYOUT, "EDIT_MESH", SELECT) is None
    assert FOLLOW.follow_target(WINDOW, "Modeling", "EDIT_MESH", SELECT) is None


def test_the_users_own_tool_change_is_not_undone():
    """Same workspace and mode: the user clicked another tool (or toggled
    Move off). Carrying here would make the strip impossible to leave."""
    FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", MOVE)
    assert FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", SELECT) is None
    assert FOLLOW.follow_target(WINDOW, ZEN, "EDIT_MESH", SELECT) is None


def test_a_non_transform_tool_is_never_carried():
    FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", SELECT)
    assert FOLLOW.follow_target(WINDOW, ZEN, "EDIT_MESH", MOVE) is None


def test_nothing_to_do_when_the_tool_is_already_active_there():
    FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", MOVE)
    assert FOLLOW.follow_target(WINDOW, ZEN, "EDIT_MESH", MOVE) is None


def test_brush_modes_keep_their_brush():
    for mode in ("SCULPT", "PAINT_TEXTURE", "PAINT_VERTEX", "PAINT_WEIGHT"):
        FOLLOW.forget()
        FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", MOVE)
        assert FOLLOW.follow_target(WINDOW, ZEN, mode, "builtin_brush.Draw") is None


def test_a_tool_the_new_mode_lacks_is_not_carried():
    FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", MOVE)
    assert FOLLOW.follow_target(
        WINDOW, ZEN, "EDIT_MESH", SELECT, lambda idname: False
    ) is None


def test_the_redraw_before_activation_does_not_cancel_the_carry():
    """The tool is activated from a timer, so the strip can draw once more
    with the old tool still active; that draw must not ask again, and must
    not be read as the user switching back."""
    FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", MOVE)
    assert FOLLOW.follow_target(WINDOW, ZEN, "EDIT_MESH", SELECT) == MOVE
    assert FOLLOW.follow_target(WINDOW, ZEN, "EDIT_MESH", SELECT) is None
    assert FOLLOW.follow_target(WINDOW, ZEN, "EDIT_MESH", MOVE) is None
    assert FOLLOW.follow_target(WINDOW, ZEN, "OBJECT", MOVE) is None


def test_windows_follow_their_own_changes():
    """Two windows on different workspaces redraw in turn; treating that as
    one window changing workspace would sync their tools on every redraw."""
    FOLLOW.follow_target(1, ZEN, "OBJECT", MOVE)
    assert FOLLOW.follow_target(2, LAYOUT, "OBJECT", SELECT) is None
    assert FOLLOW.follow_target(1, ZEN, "OBJECT", MOVE) is None
    assert FOLLOW.follow_target(2, LAYOUT, "OBJECT", SELECT) is None


def test_the_strip_feeds_the_follow_on_every_draw_and_activates_off_the_draw():
    body = HEADER_SRC.split("def _patched_tools_active_draw", 1)[1]
    body = body.split("def install_view3d_header_filter", 1)[0]
    assert body.index("_follow_transform_tool(") < body.index("_is_basic_workspace")
    follow = HEADER_SRC.split("def _follow_transform_tool", 1)[1]
    follow = follow.split("\ndef ", 1)[0]
    assert "bpy.app.timers.register(" in follow
    assert "bpy.ops" not in follow
