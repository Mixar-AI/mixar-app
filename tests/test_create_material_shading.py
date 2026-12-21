# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the real material operator with Blender's Workbench enum restriction."""

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock


def _execute(context):
    path = (Path(__file__).parents[1] / "src/scripts/mixar/modules/paint/ui/operators"
            / "create_material_op.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
               and n.name == "LAYERS_OT_CreateMaterial")
    execute = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "execute")
    material = MagicMock()
    op = Mock(type="BSDF_PRINCIPLED", ao=False, create_default_layer=True)
    namespace = dict(
        get_active_object=lambda: SimpleNamespace(active_material=material),
        get_active_material=lambda obj: obj.active_material,
        bpy=MagicMock(), Vector=MagicMock(), create_new_group_tree=MagicMock(),
        create_new_mp_channel=Mock(), check_all_channel_ios=Mock(),
        request_ui_refresh=Mock(), commit_mp_material=Mock(),
    )
    exec(compile(ast.Module([execute], []), str(path), "exec"), namespace)
    assert namespace["execute"](op, context) == {"FINISHED"}
    namespace["bpy"].ops.wm.m_new_layer.assert_called_once()
    namespace["commit_mp_material"].assert_called_once()


def test_material_preview_depends_on_render_engine():
    for engine in ("BLENDER_WORKBENCH", "BLENDER_EEVEE", "CYCLES"):
        class Shading:
            def __init__(self):
                self.type = "SOLID"

            def __setattr__(self, name, value):
                if engine == "BLENDER_WORKBENCH" and value == "MATERIAL":
                    raise TypeError('enum "MATERIAL" not found in (WIREFRAME, SOLID, RENDERED)')
                super().__setattr__(name, value)

        space = SimpleNamespace(shading=Shading())
        area = SimpleNamespace(type="VIEW_3D", spaces=[space])
        _execute(SimpleNamespace(mode="OBJECT", screen=SimpleNamespace(areas=[area]),
                                 scene=SimpleNamespace(render=SimpleNamespace(engine=engine))))
        assert space.shading.type == ("SOLID" if engine == "BLENDER_WORKBENCH" else "MATERIAL")
