# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Which of Blender's own Python classes ``bpy.types`` hands to a script.

They live in ``_bpy_types.py``. The tests that need the real ones run that file,
from the pinned source, over a stand-in for ``_bpy``. Each script runs in the
real ``ScriptExecutor``, over a ``bpy`` of the test's own."""

import os
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from test_sandbox_reads import executor, refused, run  # noqa: F401 - fixtures

from mixar.modules.space_mixie_chat.core import executor as executor_module
from mixar.modules.space_mixie_chat.core import sandbox_denylist

ROOT = Path(__file__).parents[1]
REL = "scripts/modules/_bpy_types.py"
SOURCES = [Path(root) / REL for root in (os.environ.get("MIXAR_UPSTREAM_DIR") or ROOT / "upstream", ROOT / "source")]
REFUSED = sorted(sandbox_denylist.DENIED_NATIVE_TYPES)
# A script has an instance or a subclass of each without asking bpy.types for it.
OPEN = {
    "Bone", "BoneCollection", "Collection", "CompositorNode", "EditBone", "GeometryNode", "GreasePencilDrawing",
    "Library", "Light", "Material", "Mesh", "MeshEdge", "MeshLoopTriangle", "MeshPolygon", "Node", "NodeInternal",
    "NodeSocket", "NodeTree", "NodeTreeInterfaceItem", "NodeTreeInterfaceSocket", "Object", "PoseBone",
    "PropertyGroup", "ShaderNode", "Sound", "Text", "Texture", "TextureNode", "WindowManager", "WorkSpace", "World",
}


def give(classes):
    """Only for a test that has ``run``: its ``bpy`` goes away with the test."""
    executor_module.bpy.types = types.SimpleNamespace(**classes)


@pytest.fixture
def blender(monkeypatch, run):  # noqa: F811
    """``run`` with the classes of Blender's own file on ``bpy.types``."""
    path = next((p for p in SOURCES if p.is_file()), None)
    if path is None:
        pytest.skip("Blender's source is not checked out")
    struct = type("bpy_struct", (), {"__slots__": (), "bl_rna_get_subclass_py": classmethod(lambda cls, idname: cls)})
    base = types.SimpleNamespace(bpy_struct=struct, bpy_func=type("bpy_func", (), {}), ID=type("ID", (struct,), {"__slots__": ()}),
                                 bpy_struct_meta_idprop=type("bpy_struct_meta_idprop", (type,), {}))
    module = types.ModuleType("_bpy_types")
    with monkeypatch.context() as loading:
        loading.setitem(sys.modules, "_bpy", MagicMock(name="_bpy", types=base))
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), vars(module))  # noqa: S102 - Blender's file
    classes = {name: value for name, value in vars(module).items()
               if isinstance(value, type) and not name.startswith("_")}
    give(classes)
    run.classes = classes
    return run


def test_every_class_that_blender_ships_has_been_sorted(blender):
    """A new one: read its methods before you put it in either list."""
    assert OPEN.isdisjoint(REFUSED)
    assert set(blender.classes) == OPEN | set(REFUSED)
    assert {value.__module__ for value in blender.classes.values()} == {"_bpy_types"}


def test_the_open_ones_are_handed_out(blender):
    result = blender(f"__RESULT__ = [getattr(bpy.types, n).__name__ for n in {sorted(OPEN)}]\n"
                     f"assert [n for n in {sorted(OPEN)} if not hasattr(bpy.types, n)] == []\n"
                     "assert 'Mesh' in dir(bpy.types) and 'Operator' not in dir(bpy.types)")
    assert result.success and result.return_value == sorted(OPEN), result.error


@pytest.mark.parametrize("name", REFUSED)
def test_a_refused_one_is_refused_in_every_spelling(run, name):  # noqa: F811
    give({name: type(name, (), {"__module__": "_bpy_types"})})
    for script in (f"__RESULT__ = bpy.types.{name}", f"__RESULT__ = getattr(bpy.types, '{name[:2]}' + '{name[2:]}')",
                   f"T = bpy.types\n__RESULT__ = T.{name}", f"from bpy import types\n__RESULT__ = types.{name}",
                   f"match bpy:\n    case object(types=object({name}=c)):\n        __RESULT__ = c"):
        assert f"bpy.types.{name} is not available in the sandbox" in refused(run(script)), script


@pytest.mark.parametrize("name", REFUSED)
def test_the_entry_is_what_refuses_the_real_class(blender, monkeypatch, name):
    script = f"__RESULT__ = getattr(bpy.types, '{name}').__name__"
    assert f"bpy.types.{name} is not available in the sandbox: its methods" in refused(blender(script))
    monkeypatch.setattr(sandbox_denylist, "DENIED_NATIVE_TYPES", frozenset())
    result = blender(script)
    assert result.success and result.return_value == name, result.error


@pytest.mark.parametrize("script", [
    "bpy.types.Text.as_module", "getattr(bpy.types.Text, 'as_' + 'module')",
    "bpy.types.Mesh.bl_rna_get_subclass_py('X')", "getattr(bpy.types.Mesh, 'bl_rna_get_' + 'subclass_py')('X')",
    "bpy.types.Object.children.fget.__globals__", "getattr(bpy.types.Object.children.fget, '__glo' + 'bals__')",
    "bpy.types.Object.children.fget.__code__", "getattr(bpy.types.Object.children.fget, '__co' + 'de__')",
    "bpy.types.Object.children.fget.__builtins__", "getattr(bpy.types.Object.children.fget, '__buil' + 'tins__')",
    "bpy.types.Object.evaluated_geometry.__globals__", "getattr(bpy.types.Mesh.from_pydata, '__clo' + 'sure__')",
    "getattr(bpy.types.Object, '__subcl' + 'asses__')", "bpy.types.Node.poll.__func__",
    "bpy.types.WM_OT_context_set_value", "getattr(bpy.types, 'WM_' + 'OT_context_set_value')",
    "[c for c in bpy.types.Mesh.mro() if c.__name__ == 'bpy_struct'][0].__subclasses__()",
    "match bpy.types.Object.children.fget:\n    case object(__globals__=g):\n        pass",
])
def test_the_older_denials_hold_on_the_open_ones(blender, script):
    error = refused(blender(script))
    assert "sandbox" in error
