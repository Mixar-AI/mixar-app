# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""FBX armature import must switch modes on the armature it builds (mixar-backend#2262).

``object.mode_set`` reads the context's active object to decide whether to switch, but the
switch itself acts on the view layer's active object. Importing an FBX with an armature inside
a caller's ``temp_override(active_object=...)`` therefore entered Edit mode on the new armature
and then skipped the switch back to Object mode, so the armature had no pose bones and
``set_pose_matrix_and_custom_props`` raised ``KeyError: key "root" not found``.

The real binary import is replayed headless and by the harness ``fbx_armature_override_import_e2e``
scenario; this pins the overlay's shape.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMPORTER = ROOT / 'src/scripts/addons_core/io_scene_fbx/import_fbx.py'


def _build_hierarchy():
    tree = ast.parse(IMPORTER.read_text())
    helper = next(n for n in tree.body if isinstance(n, ast.ClassDef)
                  and n.name == 'FbxImportHelperNode')
    return next(n for n in helper.body if isinstance(n, ast.FunctionDef)
                and n.name == 'build_hierarchy')


def _is_mode_set(node):
    return (isinstance(node, ast.Call)
            and ast.unparse(node.func) == 'bpy.ops.object.mode_set')


def _pins_arm(with_node):
    for item in with_node.items:
        call = item.context_expr
        if (isinstance(call, ast.Call)
                and ast.unparse(call.func) == 'bpy.context.temp_override'):
            return any(kw.arg == 'active_object' and ast.unparse(kw.value) == 'arm'
                       for kw in call.keywords)
    return False


def test_every_armature_mode_switch_pins_the_context_active_object():
    fn = _build_hierarchy()
    pinned = [w for w in ast.walk(fn) if isinstance(w, ast.With) and _pins_arm(w)]
    assert len(pinned) == 1, 'expected one temp_override(active_object=arm) block'
    inside = {id(n) for n in ast.walk(pinned[0]) if _is_mode_set(n)}
    calls = [n for n in ast.walk(fn) if _is_mode_set(n)]
    modes = sorted(ast.unparse(kw.value) for n in calls for kw in n.keywords if kw.arg == 'mode')
    assert modes == ["'EDIT'", "'OBJECT'"]
    assert all(id(n) in inside for n in calls), 'a mode_set call runs outside the pin'


def test_pose_bones_are_read_after_leaving_the_pinned_block():
    fn = _build_hierarchy()
    pinned = next(w for w in ast.walk(fn) if isinstance(w, ast.With) and _pins_arm(w))
    pose_calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
                  and ast.unparse(n.func).endswith('set_pose_matrix_and_custom_props')]
    assert pose_calls
    assert all(n.lineno > pinned.end_lineno for n in pose_calls)
