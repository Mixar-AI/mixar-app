# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the Brush tab without loading Blender's UI registration code."""

import ast
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def load_ui(file, *names, cls=None, **namespace):
    path = Path(__file__).resolve().parents[1] / "src/scripts/mixar/modules/paint/ui" / file
    tree = ast.parse(path.read_text(encoding="utf-8"))
    if cls:
        tree.body = next(n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in names]
    namespace["json"] = json
    exec(compile(tree, str(path), "exec"), namespace)
    if cls:
        return type(cls, (), {name: namespace[name] for name in names})()
    return namespace[names[0]]


class BrushToolTest(unittest.TestCase):
    def setUp(self):
        self.draw = load_ui("utils/ui_brush_panels.py", "draw_brush_tab", "draw_brush_tool_subtab")
        layout = Mock()
        for widget in (layout.box, layout.column, layout.row, layout.split):
            widget.return_value = layout
        self.layout = layout
        brush = SimpleNamespace(
            image_brush_type="DRAW", image_paint_capabilities=SimpleNamespace(has_color=True),
            color_type="COLOR", texture_slot=SimpleNamespace(map_mode="TILED", has_texture_angle=False),
            jitter_unit="BRUSH", use_smooth_stroke=False, stroke_method="SPACE",
            use_unified_color=True, use_unified_size=True, use_unified_strength=False,
            use_unified_input_samples=False, texture=None,
            color=(1, 0, 0), secondary_color=(0, 0, 0), size=120, strength=0.5, input_samples=3,
        )
        unified = SimpleNamespace(use_unified_color=False, use_unified_size=False,
                                  use_unified_strength=False, use_unified_input_samples=False,
                                  color=(0, 0, 1), secondary_color=(1, 1, 1), size=40, strength=1, input_samples=1)
        self.paint = SimpleNamespace(brush=brush, unified_paint_settings=unified)
        self.context = SimpleNamespace(mode="PAINT_TEXTURE", object=None, window_manager=SimpleNamespace(),
                                       tool_settings=SimpleNamespace(image_paint=self.paint))

    def draw_props(self, draw, *args):
        self.layout.reset_mock()
        draw(self.context, self.layout, *args)
        return {call.args[1]: call.args[0] for call in self.layout.prop.call_args_list}

    def test_switches_select_the_stroke_property_on_redraw(self):
        brush, shared = self.paint.brush, self.paint.unified_paint_settings
        ui = SimpleNamespace(brush_subtab="TOOL")
        props = self.draw_props(self.draw, ui)
        edits = dict(color=(0, 1, 0), size=75, strength=0.3, input_samples=5)
        for field, value in edits.items():
            switch = "use_unified_" + field
            initial = getattr(brush, switch)
            for enabled in (initial, not initial):
                self.assertEqual(getattr(brush, switch), enabled)
                active, inactive = (shared, brush) if enabled else (brush, shared)
                before = getattr(inactive, field)
                self.assertIs(props[field], active)
                if field == "color":
                    self.assertIs(props["secondary_color"], active)
                    self.layout.template_color_picker.assert_called_once_with(active, "color", value_slider=True)
                setattr(props[field], field, value)
                self.assertEqual(getattr(active, field), value)
                self.assertEqual(getattr(inactive, field), before)
                setattr(props[switch], switch, not enabled)
                props = self.draw_props(self.draw, ui)

    def test_channel_color_row_edits_the_active_color(self):
        handler = load_ui("../core/layer_handlers/paint_layer_handler.py", "_draw_brush_color", cls="PaintLayerHandler")
        brush, shared = self.paint.brush, self.paint.unified_paint_settings
        for enabled in (True, False):
            brush.use_unified_color, shared.use_unified_color = enabled, not enabled
            active, inactive = (shared, brush) if enabled else (brush, shared)
            active.color, inactive.color = (1, 0, 0), (0, 0, 1)
            swatch = self.draw_props(handler._draw_brush_color)["color"]
            self.assertEqual(swatch.color, (1, 0, 0))
            swatch.color = (0, 1, 0)
            self.assertEqual(active.color, (0, 1, 0))
            self.assertEqual(inactive.color, (0, 0, 1))

    def test_value_overrides_start_with_stroke_luminance(self):
        channel = SimpleNamespace()
        mp = SimpleNamespace(active_layer_index=0, layers=[SimpleNamespace(channels=[channel])],
                             channels=[SimpleNamespace(type="VALUE", name="Metallic")])
        node = SimpleNamespace(node_tree=SimpleNamespace(mp=mp))
        brush, shared = self.paint.brush, self.paint.unified_paint_settings
        for cls in ("CHANNEL_OT_ToggleCustomOverride", "CHANNEL_OT_ActivateOverrideFromLuminance"):
            op = load_ui("operators/layer_channel_ops.py", "execute", "_get_brush_luminance", cls=cls,
                         get_active_mpaint_node=lambda: node, request_ui_refresh=Mock(), rpt_=str)
            op.channel_index, op.report = 0, Mock()
            with self.subTest(operator=cls):
                for enabled, expected in ((True, 0.0722), (False, 0.2126)):
                    brush.use_unified_color, shared.use_unified_color = enabled, not enabled
                    channel.override_type, channel.override_value = "LAYER", 0.0
                    self.assertEqual(op.execute(self.context), {"FINISHED"})
                    self.assertEqual(channel.override_type, "OVERRIDE")
                    self.assertAlmostEqual(channel.override_value, expected)

    def test_new_texture_brush_keeps_own_red_and_shared_strength(self):
        brush = self.paint.brush
        brush.library, brush.blend = "Essentials", "MIX"
        brush.use_unified_color = brush.use_unified_size = False
        brush.use_unified_strength = brush.use_unified_input_samples = True
        bpy = Mock()
        bpy.data.brushes.get.return_value = None
        create = load_ui("layer/utils/brush_texture_ops.py", "get_or_create_local_brush", bpy=bpy, logger=Mock())
        package = "mixar.modules.paint.ui"
        op = load_ui("layer/channel/channel_override_image_ops.py", "_set_brush_texture",
                     cls="MOpenImageToOverrideChannel", __package__=package + ".layer.channel", bpy=bpy, rpt_=str)
        op.report = Mock()
        image = SimpleNamespace(name="Stamp", colorspace_settings=SimpleNamespace(name="sRGB"))
        for name in ("Mixar Generated Brush", "Mixar Texture Paint"):
            with self.subTest(name=name):
                local = SimpleNamespace(name=name, asset_mark=Mock(), texture_slot=None, library=None,
                                        color=(1, 1, 1), use_unified_color=True, use_unified_size=True,
                                        use_unified_strength=False, use_unified_input_samples=False)
                bpy.data.brushes.new.return_value = local
                if name == "Mixar Generated Brush":
                    self.assertIs(create(brush), local)
                else:
                    with patch.dict("sys.modules", {
                        package + ".vcol.brush_utils": Mock(),
                        package + ".layer.utils.brush_texture_ops": SimpleNamespace(get_or_create_local_brush=create),
                    }):
                        op._set_brush_texture(self.context, image)
                    self.assertIs(local.texture.image, image)
                self.assertEqual((local.use_unified_color, local.use_unified_size), (False, False))
                self.assertEqual((local.use_unified_strength, local.use_unified_input_samples), (True, True))
                self.assertEqual((local.color, local.secondary_color), ((1, 0, 0), (0, 0, 0)))
                self.assertEqual((local.size, local.strength, local.input_samples), (120, 0.5, 3))

    def local_brushes(self):
        hard = self.paint.brush
        hard.name, hard.library, hard.blend = "Paint Hard", "Essentials", "MIX"
        hard.use_unified_color = False
        brushes = {}

        def new(name, mode):
            if name in brushes:
                name = f"{name}.{len(brushes):03d}"
            brushes[name] = SimpleNamespace(name=name, library=None, asset_mark=Mock())
            return brushes[name]

        bpy = Mock()
        bpy.data.brushes.get.side_effect = brushes.get
        bpy.data.brushes.new.side_effect = new
        create = load_ui("layer/utils/brush_texture_ops.py", "get_or_create_local_brush", bpy=bpy, logger=Mock())
        return brushes, create

    def test_texture_brush_skips_saved_duplicate(self):
        brushes, create = self.local_brushes()
        original = create(self.paint.brush)
        saved = SimpleNamespace(**vars(original))
        saved.name += ".001"
        brushes[saved.name] = saved
        original.use_unified_size = False

        replacement = create(self.paint.brush)
        self.assertIsNot(replacement, saved)
        self.assertTrue(replacement.use_unified_size)

    def test_texture_brush_reuse_requires_matching_switches(self):
        _, create = self.local_brushes()
        hard = self.paint.brush
        first = create(hard)
        first.strength = 0.8
        for switch in ("use_unified_color", "use_unified_size", "use_unified_strength", "use_unified_input_samples"):
            with self.subTest(switch=switch):
                soft = SimpleNamespace(**vars(hard))
                soft.name = "Paint Soft"
                setattr(soft, switch, not getattr(hard, switch))
                second = create(soft)
                self.assertIsNot(second, first)
                self.assertEqual(getattr(second, switch), getattr(soft, switch))
                self.assertIs(create(soft), second)
        self.assertIs(create(hard), first)
        self.assertEqual(first.strength, 0.8)

    def test_channel_luminance_and_grayscale_follow_brush_color(self):
        draw = load_ui("utils/ui_channel_panels.py", "draw_channels_tab", "_update_brush_luminance", get_handler=Mock())
        update = load_ui("ui_state.py", "update_brush_value")
        ui = SimpleNamespace(brush_value=0.4, active_channel_filter="Metallic", channel_brush_values="")
        self.context.window_manager = SimpleNamespace(mixar_ui=ui)
        brush, shared = self.paint.brush, self.paint.unified_paint_settings
        for enabled in (True, False):
            brush.use_unified_color, shared.use_unified_color = enabled, not enabled
            active, inactive = (shared, brush) if enabled else (brush, shared)
            active.color, inactive.color = (0, 1, 0), (1, 0, 0)
            draw(self.context, self.layout, ui, None, SimpleNamespace(type="IMAGE", channels=[]))
            self.assertAlmostEqual(ui.brush_luminance, 0.7152)
            update(ui, self.context)
            self.assertEqual(active.color, (0.4, 0.4, 0.4))
            self.assertEqual(inactive.color, (1, 0, 0))

    def test_channel_filter_restores_value_without_changing_color(self):
        restore = load_ui("ui_state.py", "update_active_channel_filter")
        update = load_ui("ui_state.py", "update_brush_value")
        context = self.context

        class UI(dict):
            @property
            def brush_value(self):
                return self["brush_value"]

            @brush_value.setter
            def brush_value(self, value):
                self["brush_value"] = value
                update(self, context)

        ui = UI(brush_value=0.4)
        ui.prev_channel_filter = "1"
        ui.channel_brush_values = "{}"
        for channel, expected in (("3", 1.0), ("1", 0.4)):
            ui.active_channel_filter = channel
            restore(ui, context)
            self.assertEqual(ui.brush_value, expected)
            self.assertEqual(self.paint.unified_paint_settings.color, (0, 0, 1))
            self.assertEqual(self.paint.brush.color, (1, 0, 0))

    def test_draw_texture_paint_stroke_controls(self):
        draw, context, layout, brush = self.draw, self.context, self.layout, self.paint.brush
        brush.use_unified_color = False
        # Blender 5.3 exposes the method as an enum only.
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
