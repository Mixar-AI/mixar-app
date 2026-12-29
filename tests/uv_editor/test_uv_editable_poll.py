# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""UV editor buttons must be disabled whenever the native operator behind them
would refuse to run (backend#2316: "Operator bpy.ops.image.view_selected.poll()
failed, context is incorrect")."""

import ast
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mixar.modules.uv_editor.common import uv_utils

UI = Path(__file__).resolve().parents[2] / "src/scripts/mixar/modules/uv_editor/ui"

# These native polls (`ED_operator_uvmap`) accept a mesh without a UV map: they
# create one, so their buttons only need Edit Mode.
MAKES_UV_MAP = {
    "unwrap", "smart_project", "cube_project", "cylinder_project", "sphere_project", "reset",
}
NEEDS_UV_MAP = re.compile(r"bpy\.ops\.(?:uv\.(\w+)|image\.(view_selected|view_center_cursor))\(")


def _operators():
    for path in sorted(UI.glob("*/operators.py")):
        source = path.read_text(encoding="utf-8")
        for node in ast.parse(source).body:
            if isinstance(node, ast.ClassDef):
                yield node.name, ast.get_source_segment(source, node)


def test_every_operator_needing_uvs_polls_for_them():
    needs = {}
    for name, body in _operators():
        natives = {a or b for a, b in NEEDS_UV_MAP.findall(body)} - MAKES_UV_MAP
        if natives:
            needs[name] = "poll_mixar_uv_editable(context)" in body
    assert {"MIXAR_OT_view_selected", "MIXAR_OT_arrange_islands"} <= set(needs)
    assert [name for name, ok in needs.items() if not ok] == []


def test_operators_creating_a_uv_map_stay_available_without_one():
    bodies = dict(_operators())
    for name in ("MIXAR_OT_unwrap", "MIXAR_OT_cube_project", "MIXAR_OT_reset_uvs"):
        assert "poll_mixar_uv_edit_mode(context)" in bodies[name]


def _context(regions=("HEADER", "WINDOW"), mode="MIXAR_UV"):
    area = SimpleNamespace(
        type="IMAGE_EDITOR",
        spaces=SimpleNamespace(active=SimpleNamespace(mode=mode)),
        regions=[SimpleNamespace(type=t) for t in regions],
    )
    context = MagicMock()
    context.screen.areas = [area]
    return context, area


@pytest.mark.parametrize("native", [True, False])
def test_poll_asks_the_native_operator_in_the_uv_editor(monkeypatch, native):
    bpy = MagicMock()
    bpy.ops.uv.select_all.poll.return_value = native
    monkeypatch.setattr(uv_utils, "bpy", bpy)
    context, area = _context()

    assert uv_utils.poll_mixar_uv_editable(context) is native
    context.temp_override.assert_called_once_with(area=area, region=area.regions[1])


@pytest.mark.parametrize("kwargs", [{"mode": "UV"}, {"regions": ("HEADER",)}])
def test_poll_is_false_without_a_mixar_uv_editor(kwargs):
    context, _area = _context(**kwargs)
    assert uv_utils.poll_mixar_uv_editable(context) is False
    context.temp_override.assert_not_called()
