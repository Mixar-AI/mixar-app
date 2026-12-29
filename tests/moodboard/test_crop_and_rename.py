# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


import ast
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

UI = Path(__file__).resolve().parents[2] / "src/scripts/mixar/modules/moodboard/ui"


def _crop(name):
    path = UI / "operators/moodboard_crop_ops.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name.endswith(name))


def _method(cls, name, **ns):
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[method], type_ignores=[]), "crop", "exec"), ns)
    return ns[name]


@pytest.mark.parametrize("key", ["RET", "NUMPAD_ENTER"])
@pytest.mark.parametrize("result", [{"FINISHED"}, {"CANCELLED"}])
def test_outer_modal_owns_the_crop_checkpoint_only_on_success(key, result):
    cls = _crop("crop_tool")
    options = next(n for n in cls.body if isinstance(n, ast.Assign) and n.targets[0].id == "bl_options")
    assert "UNDO" in ast.literal_eval(options.value)
    fake = Mock()
    fake.ops.mixie.moodboard_apply_crop.return_value = result
    modal = _method(cls, "modal", bpy=fake)
    context = Mock()
    assert modal(Mock(), context, NS(type=key, value="PRESS")) == result
    context.window.cursor_modal_restore.assert_called_once()
    fake.ops.mixie.moodboard_apply_crop.assert_called_once_with()


def test_cancelled_native_crop_releases_tool_without_packing_or_claiming_success():
    reset, fake, op = Mock(), Mock(), Mock()
    fake.data.images = {}
    fake.ops.mixie.moodboard_crop_image.return_value = {"CANCELLED"}
    execute = _method(_crop("apply_crop"), "execute", bpy=fake, reset_tool_state=reset,
                      validate_selection_region=lambda state: (True, 0, 0, .5, .5))
    state = NS(target_image_index=0)
    context = NS(scene=NS(mixie_edit_tool_state=state, mixie_moodboard_images=[object()]))
    assert execute(op, context) == {"CANCELLED"}
    reset.assert_called_once_with(state, context)
    op.report.assert_not_called()


def test_rename_invocation_is_scoped_to_its_own_menu_row():
    text = (UI / "moodboard_menus.py").read_text(encoding="utf8")
    row = text.split("rename_row = layout.row()", 1)[1].split("delete = layout.operator", 1)[0]
    assert row.index("rename_row.operator_context = 'INVOKE_DEFAULT'") < row.index("rename_row.operator(")
    assert '"mixie.moodboard_rename_node"' in row
    assert 'rename.node_id = action_node.node_id' in row
