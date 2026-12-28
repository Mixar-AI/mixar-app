# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


"""Operator flags and projection dispatch as used by the UV sidebar."""

import ast
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

UI = Path(__file__).resolve().parents[2] / "src/scripts/mixar/modules/uv_editor/ui"


def _operators(group):
    return ast.parse((UI / group / "operators.py").read_text(encoding="utf-8"))


def test_image_button_arguments_are_not_restored_by_the_next_click():
    expected = {"MIXAR_OT_image_save_as": {"copy"},
                "MIXAR_OT_image_flip": {"use_flip_x", "use_flip_y"},
                "MIXAR_OT_image_invert": {"invert_r", "invert_g", "invert_b", "invert_a"}}
    actual = {}
    for cls in _operators("image").body:
        if not isinstance(cls, ast.ClassDef) or cls.name not in expected:
            continue
        for field in cls.body:
            if isinstance(field, ast.AnnAssign):
                kw = {arg.arg: ast.literal_eval(arg.value) for arg in field.annotation.keywords}
                assert kw["default"] is False and "SKIP_SAVE" in kw["options"]
                actual.setdefault(cls.name, set()).add(field.target.id)
    assert actual == expected


@pytest.fixture
def projection():
    # Exercise the dispatcher against a recording bpy.ops instead of a mock base class.
    tree = _operators("projection")
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef)
            or isinstance(n, ast.Assign) and n.targets[0].id in {"_PLANE", "_PROJECTION_OPERATOR"}]
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "MIXAR_OT_project")
    defs += [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "execute"]
    ns = dict(bpy=Mock(), get_operator_properties=Mock(), get_mixar_uv_image_editor=Mock())
    exec(compile(ast.Module(body=defs, type_ignores=[]), "projection", "exec"), ns)
    return NS(**ns)


@pytest.mark.parametrize("mode", ["CUBE", "CYLINDER", "SPHERE", "CAMERA", "NORMAL", "PLANAR"])
def test_dispatch_passes_only_the_displayed_settings(projection, mode):
    ctx = NS(window_manager=NS(mixar_uv_ui=NS(projection_type=mode)))
    projection.get_operator_properties.return_value = NS(scale=0.25, correct_aspect=False,
                                                         axis="X", center_uvs=False)
    called = getattr(projection.bpy.ops.mixar, mode.lower() + "_project")
    called.return_value = {"CANCELLED"}
    assert projection.execute(Mock(), ctx) == {"CANCELLED"}
    settings = {}
    if mode in ("CAMERA", "NORMAL", "PLANAR"):
        projection.get_operator_properties.assert_called_once_with(ctx, "mixar." + mode.lower() + "_project")
        settings = dict(scale=0.25, correct_aspect=False)
        if mode == "PLANAR":
            settings.update(axis="X", center_uvs=False)
    else:
        projection.get_operator_properties.assert_not_called()
    called.assert_called_once_with("EXEC_DEFAULT", **settings)


@pytest.mark.parametrize("size, expected", [(None, 1), ((64, 0), 1), ((64, 32), 2), ((32, 64), 0.5)])
def test_aspect_fallback_and_orientation(projection, size, expected):
    projection.get_mixar_uv_image_editor.return_value.spaces.active.image = NS(size=size) if size else None
    assert projection._aspect(None, False) == 1
    projection.get_mixar_uv_image_editor.assert_not_called()
    assert projection._aspect(None, True) == expected
    projection.get_mixar_uv_image_editor.assert_called_once()


def test_layout_picker_keeps_the_panel_size_with_an_image_open():
    from contextlib import nullcontext

    area = NS(image=NS(size=(64, 32)))
    props = NS(mode="PNG", size=(200, 100), opacity=0.5, export_all=False,
               modified=False, export_tiles="NONE")
    ctx = NS(temp_override=Mock(return_value=nullcontext()))
    cls = next(n for n in _operators("export").body if isinstance(n, ast.ClassDef))
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "execute")
    ns = dict(bpy=Mock(), with_uv_context=lambda fn: fn, get_operator_properties=lambda *_: props,
              capture_export_initiated=Mock(), watch_native_completion=Mock())
    exec(compile(ast.Module(body=[method], type_ignores=[]), "export", "exec"), ns)
    assert ns["execute"](None, ctx, area) == {"FINISHED"}
    ctx.temp_override.assert_called_once_with(area=None, region=None)
    ns["bpy"].ops.uv.export_layout.assert_called_once_with("INVOKE_DEFAULT", **vars(props))
    assert area.image.size == (64, 32)
