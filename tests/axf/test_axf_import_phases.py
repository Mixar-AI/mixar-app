# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The slow half of an AxF import touches no Blender data, so a worker can run it."""

import ast
import os
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
AXF = ROOT / "src/scripts/mixar/modules/axf"


def _functions(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}


def test_preparation_never_reads_bpy():
    functions = _functions(AXF / "core/blender_import.py")
    for name in ("prepare_import", "_prepare_car_paint", "_prepare_svbrdf",
                 "_data_exr", "_preview_exr", "_write_exr"):
        used = {n.id for n in ast.walk(functions[name]) if isinstance(n, ast.Name)}
        assert "bpy" not in used, name


def test_only_the_file_browser_import_uses_the_worker():
    src = (AXF / "ui/operators/axf_import_ops.py").read_text(encoding="utf-8")
    assert "self.options.is_invoke and not bpy.app.background" in src
    worker = src[src.index("def run():"):src.index("self._job, self._lock = job, lock")]
    assert "prepare_import(" in worker and "bpy" not in worker


def _execute(filename, operator, **globals_):
    # The standalone bpy stub cannot instantiate an RNA operator. Run its real method.
    src = AXF / "ui/operators" / filename
    cls = next(c for c in ast.parse(src.read_text()).body if isinstance(c, ast.ClassDef) and c.name == operator)
    fn = next(f for f in cls.body if isinstance(f, ast.FunctionDef) and f.name == "execute")
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(src), "exec"), globals_)
    return globals_["execute"]


@pytest.fixture(params=["is_repeat", "is_repeat_last"])
def repeat(request):
    return NS(is_invoke=True, is_repeat=request.param == "is_repeat", is_repeat_last=request.param == "is_repeat_last")


@pytest.mark.parametrize("damaged", [False, True])
def test_import_repeat_finishes_inline_even_on_error(monkeypatch, repeat, damaged):
    from mixar.modules.axf.core import blender_import

    execute = _execute("axf_import_ops.py", "MIXIE_OT_import_axf", bpy=NS(app=NS(background=False)))
    op = Mock(options=repeat, filepath="scan.axf", make_tileable=False)
    op._finish.return_value = {"FINISHED"}
    op._fail.return_value = {"CANCELLED"}
    read = Mock(side_effect=ValueError("damaged") if damaged else None)
    monkeypatch.setattr(blender_import, "import_axf", read)
    assert execute(op, NS()) == ({"CANCELLED"} if damaged else {"FINISHED"})
    assert read.call_args.kwargs["make_tileable"] is False
    op._start_worker.assert_not_called()


def test_unreal_repeat_waits_even_with_file_browser_flag(repeat):
    execute = _execute("axf_unreal_ops.py", "MIXIE_OT_axf_export_unreal_textures")
    op = Mock(options=repeat, _from_ui=True, directory="out")
    op._finish.return_value = {"FINISHED"}
    context = NS(window=object(), window_manager=Mock())
    assert execute(op, context) == {"FINISHED"}
    op._start.return_value.join.assert_called_once()
    assert not context.window_manager.mock_calls
    repeat.is_repeat = repeat.is_repeat_last = False
    assert execute(op, context) == {"RUNNING_MODAL"}
    context.window_manager.modal_handler_add.assert_called_once_with(op)


def test_fit_repeat_applies_before_return_without_a_timer(monkeypatch, repeat):
    import bpy
    from mixar.modules.axf.core import eevee_upgrade as fit

    execute = _execute("axf_eevee_ops.py", "MIXIE_OT_axf_add_eevee_fit")
    register, apply, worker = Mock(), Mock(), Mock()
    monkeypatch.setattr(bpy.app.timers, "register", register)
    monkeypatch.setattr(fit, "_state", {"running": False})
    monkeypatch.setattr(fit, "car_paint_nodes_without_fit", lambda mats: ["paint"])
    monkeypatch.setattr(fit, "_apply", apply)

    def start(targets, done):
        worker.join.side_effect = lambda: done(targets)
        return worker

    monkeypatch.setattr(fit, "start", start)
    assert execute(Mock(options=repeat, all_materials=False), NS(active_object=None)) == {"FINISHED"}
    apply.assert_called_once_with(["paint"])
    register.assert_not_called()
    assert not fit.is_running()


def test_bake_execute_already_waits_for_fit(repeat):
    worker = Mock()

    def start(mat, done, flakes):
        worker.join.side_effect = lambda: done("fit")
        return worker

    execute = _execute("axf_standard_ops.py", "MIXIE_OT_axf_bake_standard",
                       _active_material=lambda ctx: "paint", _gather_start=start)
    op, ctx = Mock(options=repeat), NS()
    execute(op, ctx)
    op._finish.assert_called_once_with(ctx, "paint", "fit")


@pytest.mark.parametrize("mode", ["ORIGINAL", "EDITED"])
def test_export_scan_warns_only_when_edits_are_omitted(monkeypatch, mode):
    from mixar.modules.axf import constants as C
    from mixar.modules.axf.core import blender_import, edit_export

    execute = _execute("axf_import_ops.py", "MIXIE_OT_export_axf", os=os)
    inputs = {key: NS(is_linked=False, default_value=value) for key, value in edit_export.SCAN_DEFAULTS.items()}
    node = NS(bl_idname=C.SVBRDF_NODE_IDNAME, inputs=inputs)
    mat = NS(node_tree=NS(nodes=[node]))
    context = NS(active_object=NS(active_material=mat))
    op = Mock(filepath="scan.axf", mode=mode)
    op._edits.return_value = edit_export.material_edits(mat, C.NODE_IDNAME)
    monkeypatch.setattr(blender_import, "export_axf", Mock(return_value="digest"))
    assert execute(op, context) == {"FINISHED"}
    assert op.report.call_args.args[0] == {"INFO"}
    inputs["Diffuse Tint"].default_value = (0.2, 1, 0.2, 1)
    inputs["Normal Strength"].is_linked = True
    assert execute(op, context) == {"FINISHED"}
    level, message = op.report.call_args.args
    assert level == {"WARNING"} and "are not in it" in message
    assert "Diffuse Tint" in message and "Normal Strength" in message
