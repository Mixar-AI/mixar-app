# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""One set of canvas controls, hosted by both native moodboard regions."""

from math import ceil

import blf
from bpy.app.translations import pgettext_iface
from bpy.types import Panel

from ...core.canvas_context import is_moodboard_context
from ...core.canvas_template_fit import canvas_template_strip_items
from ...core.node_templates import available_templates
from ..canvas_template_helpers import draw_template


def _ui_scale(context) -> float:
    try:
        return float(context.preferences.system.ui_scale) or 1.0
    except Exception:
        return 1.0


# Square arrow buttons at the strip's ends; the native host sizes them
# 1.6 widget units wide (mixie_moodboard_template_strip.cc).
ARROW_UNITS = 1.6


def _draw_scroll_arrow(layout, *, page, icon):
    surface = layout.mixar_surface(theme='ZEN', density='COMPACT')
    surface.operator_context = 'INVOKE_DEFAULT'
    row = surface.row()
    row.alignment = 'LEFT'
    row.scale_y = 1.6
    col = row.column()
    col.ui_units_x = ARROW_UNITS
    op = col.operator("mixie.moodboard_template_scroll", text="", icon=icon)
    op.page = page
    col.mixar_style(component='ACTION', variant='SECONDARY')


class _CanvasPanel:
    bl_label = ""
    bl_space_type = 'MIXIE'
    bl_region_type = 'WINDOW'
    bl_options = {'HIDE_HEADER'}

    @classmethod
    def poll(cls, context):
        return is_moodboard_context(context)


class MIXIE_PT_canvas_tools(_CanvasPanel, Panel):
    bl_idname = "MIXIE_PT_canvas_tools"

    def draw(self, context):
        from ..moodboard_toolbar import draw_moodboard_add_tools

        draw_moodboard_add_tools(self.layout, context)


class MIXIE_PT_canvas_templates(_CanvasPanel, Panel):
    bl_idname = "MIXIE_PT_canvas_templates"

    def draw(self, context):
        surface = self.layout.mixar_surface(theme='ZEN', density='COMPACT')
        surface.operator_context = 'INVOKE_DEFAULT'
        row = surface.row()
        row.alignment = 'LEFT'
        row.scale_y = 1.6
        scale = _ui_scale(context)
        widget_unit = context.moodboard_chrome_widget_unit
        font = context.moodboard_chrome_font
        # Match the native Action painter (mixar/components.cc): Body type,
        # default-density inset/icon metrics, and its native-layout unit.
        unit = .65 * scale
        blf.size(font, 18 * unit)
        # Every available template, in priority order. The native host
        # scrolls and clips the row, fading whichever button an edge cuts.
        for item in canvas_template_strip_items(available_templates()):
            width = ceil(blf.dimensions(font, pgettext_iface(item[1]))[0]
                         + (2 * 20 + 18 + 8) * unit) + 2
            draw_template(row, item, width_units=width / widget_unit)


class MIXIE_PT_canvas_template_prev(_CanvasPanel, Panel):
    bl_idname = "MIXIE_PT_canvas_template_prev"

    def draw(self, context):
        _draw_scroll_arrow(self.layout, page=-1, icon='BACK')


class MIXIE_PT_canvas_template_next(_CanvasPanel, Panel):
    bl_idname = "MIXIE_PT_canvas_template_next"

    def draw(self, context):
        _draw_scroll_arrow(self.layout, page=1, icon='FORWARD')


classes = (
    MIXIE_PT_canvas_tools,
    MIXIE_PT_canvas_templates,
    MIXIE_PT_canvas_template_prev,
    MIXIE_PT_canvas_template_next,
)
