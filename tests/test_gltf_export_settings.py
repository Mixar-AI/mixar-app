# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Baking editor's glTF settings match the bundled exporter (mixar-backend#2462).

``wm.m_export_gltf`` passes every ``MGltfExportSettings`` property to
``export_scene.gltf``, and Blender rejects the whole call over one unknown name.
An exporter update dropped the two WebP options and every export failed.

The tab and the export file window draw the exporter's own panels with these
settings, so a name that only the panels know stops the rest from drawing.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "src/scripts/mixar/modules/paint/ui/asset_export/gltf_export_settings.py"
OPERATOR = ROOT / "src/scripts/mixar/modules/paint/ui/asset_export/gltf_export_operator.py"
EXPORTER = ROOT / "src/scripts/addons_core/io_scene_gltf2/__init__.py"


def _properties(path, class_names=None):
    """``{property: its enum identifiers, or None}`` declared in ``path``'s classes."""
    found = {}
    for cls in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(cls, ast.ClassDef) or (class_names and cls.name not in class_names):
            continue
        for node in cls.body:
            if not isinstance(node, ast.AnnAssign) or not isinstance(node.annotation, ast.Call):
                continue
            items = next((k.value for k in node.annotation.keywords if k.arg == "items"), None)
            choices = None
            if isinstance(items, (ast.Tuple, ast.List)):
                choices = {item.elts[0].value for item in items.elts}
            found[node.target.id] = choices
    return found


def _excluded():
    for node in ast.parse(OPERATOR.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "_EXCLUDE":
            return ast.literal_eval(node.value)
    raise AssertionError("_EXCLUDE not found")


def test_the_exporter_accepts_every_setting_and_choice():
    ours = _properties(SETTINGS)
    accepted = _properties(EXPORTER, {"ConvertGLTF2_Base", "ExportGLTF2_Base", "ExportGLTF2"})
    assert len(ours) > 50 and len(accepted) > 50, "the settings were not found"
    unknown = sorted(set(ours) - _excluded() - set(accepted))
    assert not unknown, f"export_scene.gltf has no such options: {unknown}"
    for name, choices in ours.items():
        if choices and accepted.get(name):
            assert choices <= accepted[name], f"{name}: {sorted(choices - accepted[name])}"


def _panel_reads():
    """Every setting the exporter panels we draw read, following the panels they call."""
    functions = {n.name: n for n in ast.parse(EXPORTER.read_text(encoding="utf-8")).body
                 if isinstance(n, ast.FunctionDef)}
    drawn = {alias.name for node in ast.walk(ast.parse(OPERATOR.read_text(encoding="utf-8")))
             if isinstance(node, ast.ImportFrom) and node.module == "io_scene_gltf2" for alias in node.names}
    read, todo = set(), sorted(drawn)
    while todo:
        for node in ast.walk(functions.pop(todo.pop(), ast.Pass())):
            if isinstance(node, ast.Attribute) and getattr(node.value, "id", "") == "operator":
                read.add(node.attr)
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in functions:
                    todo.append(node.func.id)
                elif getattr(node.func, "attr", "") == "prop" and getattr(node.args[0], "id", "") == "operator":
                    read.add(node.args[1].value)
    return read


def test_the_exporter_panels_find_every_setting_they_read():
    read = _panel_reads()
    assert len(read) > 50, "the panels were not found"
    missing = sorted(read - set(_properties(SETTINGS)))
    assert not missing, f"the exporter panels read settings we do not have: {missing}"
