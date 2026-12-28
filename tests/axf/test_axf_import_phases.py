# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The slow half of an AxF import touches no Blender data, so a worker can run it."""

import ast
import sys
from pathlib import Path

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
