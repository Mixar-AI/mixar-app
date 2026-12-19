# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the Brush tab without loading Blender's UI registration code."""

import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


def load_draw():
    path = (Path(__file__).resolve().parents[1] /
            "src/scripts/mixar/modules/paint/ui/utils/ui_brush_panels.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in {"draw_brush_tab", "draw_brush_tool_subtab"}]
    namespace = {}
    exec(compile(tree, str(path), "exec"), namespace)
    return namespace["draw_brush_tab"]


class BrushToolTest(unittest.TestCase):
    def test_draw_texture_paint_stroke_controls(self):
        draw = load_draw()
        layout = Mock()
        for widget in (layout.box, layout.column, layout.row, layout.split):
            widget.return_value = layout
        # Blender 5.3 exposes the method as an enum only.
        brush = SimpleNamespace(
            image_brush_type="DRAW", image_paint_capabilities=SimpleNamespace(has_color=True),
            color_type="COLOR", texture_slot=SimpleNamespace(map_mode="TILED", has_texture_angle=False),
            jitter_unit="BRUSH", use_smooth_stroke=False,
        )
        unified = SimpleNamespace(use_unified_color=False, use_unified_size=False,
                                  use_unified_strength=False)
        paint = SimpleNamespace(brush=brush, unified_paint_settings=unified)
        context = SimpleNamespace(mode="PAINT_TEXTURE", tool_settings=SimpleNamespace(image_paint=paint))
        for method in ("SPACE", "AIRBRUSH", "ANCHORED", "LINE", "CURVE", "DOTS", "DRAG_DOT"):
            with self.subTest(method=method):
                layout.reset_mock()
                brush.stroke_method = method
                draw(context, layout, SimpleNamespace(brush_subtab="TOOL"))
                props = {call.args[1] for call in layout.prop.call_args_list if call.args[0] is brush}
                self.assertIn("color", props)
                self.assertIn("use_smooth_stroke", props)
                self.assertEqual("rate" in props, method == "AIRBRUSH")
                self.assertEqual("use_edge_to_edge" in props, method == "ANCHORED")
                self.assertEqual(layout.template_ID.called, method == "CURVE")
                for prop in ("dash_ratio", "dash_samples"):
                    self.assertEqual(prop in props, method in {"SPACE", "LINE", "CURVE"})
