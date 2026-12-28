# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Zen-only viewport scene toolbar and Move/Rotate/Scale tool strip.

The header uses native controls with reference-matched toolbar presentation.
A compact selection menu floats in the transparent tool header. Engine
workspaces, including Texturing, keep Blender's original headers and tools. Workspace identity owns this filtering,
so a global preference cannot remove controls from a different editor.

The one addition to an Engine header is the Scenes drawer toggle, prepended
on the window's main 3D View only (the viewport that hosts the drawer), so
parallel scene tabs open from the same place in both modes.
"""

import functools

import bpy

from mixar.config.logging_config import get_logger

from ...constants import BASIC_WORKSPACE_NAME, ZEN_TRANSFORM_TOOL_IDS
from ...core import viewport_guides, zen_tool_follow, zen_toolbar_layout
from ..operators import zen_tool_toggle
from . import zen_scene_controls
from .zen_object_controls import draw_object_controls

_logger = get_logger(__name__)

_original_header_draw = None
_original_tool_header_draw = None
_original_tools_active_draw = None

# Button height as a multiple of the widget unit. The design's strip is
# 138 px tall for three buttons at 1x (46 px each) and the widget unit is
# 20 px there, so 2.3 reproduces it. Blender's stock toolbar uses 1.75.
_ZEN_TOOL_SCALE_Y = 2.3

# One toolbar icon column. `UI_TOOLBAR_COLUMN` is 1.25 * 32 px and the
# widget unit is 20 px, so two units is the column the glyphs were drawn
# for. The tools panel root is itself a column and stretches every child
# to the region width; without this the glass pane (radius = half the
# short side) becomes a horizontal capsule and the glyphs sit on its left.
_ZEN_TOOL_UNITS_X = 2.0

_DEFAULT_FALLBACK_TOOL = "builtin.select"

"""Safety net for `VIEW3D_PT_tools_active.tool_fallback_id`, which is
`"builtin.select"` (Tweak, the stock first tool). Only used if the panel has
not been registered yet — the attribute is read live when it is."""


def _is_basic_workspace(context) -> bool:
    """True if the viewport's workspace is the Zen Mode workspace."""
    ws = getattr(context, "workspace", None)
    return ws is not None and ws.name == BASIC_WORKSPACE_NAME


def _hosts_scenes_drawer(context) -> bool:
    """True when this header's 3D View shows the window's Scenes drawer.

    The native region poll owns the answer (the window's largest 3D View), so
    the toggle sits above the panel it opens and a split layout shows one.
    """
    area = getattr(context, "area", None)
    hosts = getattr(area, "mixar_scenes_drawer_hosts", None)
    if hosts is None:
        return False
    try:
        return bool(hosts())
    except Exception:  # noqa: BLE001 — never raise from a draw callback
        return False


def _draw_engine_scenes_button(layout, context) -> None:
    """Zen's Scenes hamburger at the head of an Engine viewport's stock header.

    The same native toggle (`view3d.scenes_drawer_toggle`, Ctrl+`): it expands
    to "Scene" on hover and marks an open drawer or a tab that needs the user.
    """
    if not _hosts_scenes_drawer(context):
        return
    surface = layout.mixar_surface(theme="ZEN", density="COMPACT").row()
    zen_scene_controls.draw_scenes_button(surface, context)


def _patched_header_draw(self, context):
    """Draw the Zen scene toolbar; retain the full stock header elsewhere."""
    if not _is_basic_workspace(context):
        _draw_engine_scenes_button(self.layout, context)
        if _original_header_draw is not None:
            _original_header_draw(self, context)
        return

    layout = self.layout
    view = context.space_data
    if view is None or not hasattr(view, "shading"):
        return
    shading = view.shading

    # Side lanes reserve space around the shading cluster. Narrow windows
    # move scene settings into native popovers instead of clipping controls.
    tier = zen_scene_controls.header_tier(context)
    left = layout.row(align=False)
    # Let child controls own their widths; a smaller parent budget squeezes
    # the leading Add menu before the native header can adapt.
    zen_scene_controls.draw_left(left, context, tier=tier)
    zen_scene_controls.draw_feedback(left, context)
    layout.separator_spacer()

    # The reference's compact X-ray chip and native shading enum share the
    # centered lane. RNA still filters the available modes for each engine.
    cluster = layout.row(align=False)
    minimal = tier == zen_toolbar_layout.MINIMAL
    if not minimal:
        zen_scene_controls.draw_guides(cluster, context)
    surface = cluster.mixar_surface(theme="ZEN")
    row = surface.row(align=True)
    if minimal:
        # The shading popover keeps every mode; its trigger shows the current one.
        icon = shading.bl_rna.properties["type"].enum_items[shading.type].icon
        row.popover(panel="VIEW3D_PT_shading", text="", icon=icon)
    else:
        row.prop(shading, "type", text="", expand=True)
        row.popover(panel="VIEW3D_PT_shading", text="", icon="DOWNARROW_HLT")
    row.mixar_style(component="TOOLBAR", variant="GHOST", all_items=True)

    layout.separator_spacer()
    right = layout.row(align=False)
    right.alignment = "RIGHT"
    zen_scene_controls.draw_right(right, context, tier=tier)


def _draw_zen_guides(self, context):
    if _is_basic_workspace(context):
        self.layout.operator(
            "mixar.zen_toggle_guides", text="Grid & Relationship Lines", icon="GRID",
            depress=viewport_guides.guides_shown(context.space_data),
        )


def _patched_tool_header_draw(self, context):
    """Replacement for VIEW3D_HT_tool_header.draw.

    Zen mode: center the selection menu over the viewport. The region
    overlaps and clears transparent; only the native controls paint a surface.
    Engine mode: defer to the original draw.
    """
    if not _is_basic_workspace(context):
        if _original_tool_header_draw is not None:
            _original_tool_header_draw(self, context)
        return
    draw_object_controls(self.layout, context)


def _tool_helper():
    """Blender's ToolSelectPanelHelper, or None if bl_ui is unavailable.

    Imported lazily: the module is part of Blender's own startup scripts, so
    it is always present in practice, but a missing import must degrade to
    the stock toolbar rather than raising inside a draw callback.
    """
    try:
        from bl_ui.space_toolsystem_common import ToolSelectPanelHelper
    except Exception:  # noqa: BLE001 — never raise from a draw callback
        return None
    return ToolSelectPanelHelper


def _active_tool_idname(helper, context):
    """idname of the viewport's active tool, or None when unreadable.

    `tool_active_from_context` dereferences `context.space_data` internally,
    hence the guard — this runs inside a draw callback, which must never
    raise.
    """
    if helper is None:
        return None
    try:
        return getattr(helper.tool_active_from_context(context), "idname", None)
    except Exception:  # noqa: BLE001 — never raise from a draw callback
        return None


def _fallback_tool_idname():
    """The viewport toolbar's own fallback tool idname.

    Read off the registered panel so a change to
    ``VIEW3D_PT_tools_active.tool_fallback_id`` is picked up rather than
    duplicated here.
    """
    panel = getattr(bpy.types, "VIEW3D_PT_tools_active", None)
    return getattr(panel, "tool_fallback_id", None) or _DEFAULT_FALLBACK_TOOL


def _tool_resolves(panel_cls, context):
    """Predicate: does an idname still resolve to a tool in this context?

    Used to reject a remembered tool that no longer exists in the current
    mode (a brush idname after leaving paint mode): activating it would
    return ``{'CANCELLED'}`` and leave the strip's exit looking dead.
    """

    def _resolves(idname):
        try:
            item, _index = panel_cls._tool_get_by_id(context, idname)
        except Exception:  # noqa: BLE001 — never raise from a draw callback
            return False
        return item is not None

    return _resolves


def _activate_followed_tool(window_key, workspace_name, mode, idname):
    """Timer body: activate ``idname`` for the context the draw decided on.

    A tool cannot be set from inside a draw callback. By the time this runs
    the window may have moved on again, so the workspace and mode are checked
    and a stale request is dropped.
    """
    try:
        for window in bpy.context.window_manager.windows:
            if window.as_pointer() != window_key:
                continue
            if window.workspace.name != workspace_name:
                break
            area = next((a for a in window.screen.areas if a.type == "VIEW_3D"), None)
            if area is None:
                break
            with bpy.context.temp_override(window=window, area=area):
                if bpy.context.mode == mode:
                    bpy.ops.wm.tool_set_by_id(name=idname, space_type="VIEW_3D")
            break
    except Exception as exc:  # noqa: BLE001 — a timer must never raise
        _logger.debug("zen tool follow skipped: %s", exc)
    return None


def _follow_transform_tool(cls, context, active_idname):
    """Carry the transform tool into a new mode or workspace (`zen_tool_follow`)."""
    window = getattr(context, "window", None)
    workspace = getattr(context, "workspace", None)
    if window is None or workspace is None or active_idname is None:
        return
    try:
        window_key = window.as_pointer()
        mode = context.mode
    except Exception:  # noqa: BLE001 — never raise from a draw callback
        return
    idname = zen_tool_follow.follow_target(
        window_key, workspace.name, mode, active_idname, _tool_resolves(cls, context)
    )
    if idname is not None:
        bpy.app.timers.register(
            functools.partial(
                _activate_followed_tool, window_key, workspace.name, mode, idname
            ),
            first_interval=0.0,
        )


def _zen_tool_top_gap(context, tool_count: int) -> float:
    """Separator factor that vertically centres `tool_count` buttons.

    Panels are content-sized, so `separator_spacer()` — which only
    distributes leftover space, and only in horizontal layouts — cannot
    centre anything here. The gap is measured instead, mirroring the two
    formulas it depends on:

    * `U.widget_unit = round(18 * scale_factor) + 2 * pixelsize`
      (`wm_window.cc`), exposed as `system.ui_scale` / `system.pixel_size`.
    * `uiLayout::separator(factor)` spends `int(6 * UI_SCALE_FAC * factor)`
      px in a column (`interface_layout.cc`).

    Approximate to within the panel's own top padding, which is a few px.
    The TOOLS region is laid out against the viewport, so the pill stays
    centred when the Scenes drawer pushes the viewport right.
    """
    region = getattr(context, "region", None)
    if region is None:
        return 0.0

    system = context.preferences.system
    ui_scale = getattr(system, "ui_scale", 1.0) or 1.0
    pixel_size = getattr(system, "pixel_size", 1.0) or 1.0

    widget_unit = round(18.0 * ui_scale) + 2.0 * pixel_size
    group_height = tool_count * widget_unit * _ZEN_TOOL_SCALE_Y
    gap_px = (region.height - group_height) * 0.5
    if gap_px <= 0.0:
        return 0.0
    return gap_px / (6.0 * ui_scale)


def _patched_tools_active_draw(self, context):
    """Replacement for VIEW3D_PT_tools_active.draw.

    Zen mode: Move / Rotate / Scale only, as one vertically centred group.
    Engine mode: defer to the original draw.

    The buttons stay stock ``wm.tool_set_by_id`` buttons — same tool ids, same
    icons off the real ToolDefs, same operator — because that is the only way
    Blender draws them as toolbar tools: ``but_is_tool`` matches the button's
    operator against ``WM_OT_tool_set_by_id`` by pointer, and that one test
    picks the toolbar widget style, the toolbar icon size, the icon
    desaturation and Mixar's toolbar SVG scaling. What makes the strip behave
    like three toggles is the ``name`` each button carries: a click on the
    already-active one is handed the tool to step back to instead of its own
    (see `zen_tool_toggle`).
    """
    helper = _tool_helper()
    cls = type(self)
    active_idname = _active_tool_idname(helper, context)
    # Where the strip's "off" should return to. Noted on every draw, in every
    # workspace, so a tool picked in Engine Mode (or from a keymap) is already
    # the way out by the time Zen Mode comes up.
    zen_tool_toggle.note_active_tool(active_idname)
    _follow_transform_tool(cls, context, active_idname)

    if not _is_basic_workspace(context):
        if _original_tools_active_draw is not None:
            _original_tools_active_draw(self, context)
        return

    items = []
    if helper is not None:
        for idname in ZEN_TRANSFORM_TOOL_IDS:
            try:
                item, _index = cls._tool_get_by_id(context, idname)
            except Exception:  # noqa: BLE001 — never raise from a draw callback
                item = None
            if item is not None:
                items.append((idname, item))

    if not items:
        # Modes whose toolbar IS the tool set (sculpt / paint brushes) have
        # no transform tools; an empty strip there would strand the user.
        if _original_tools_active_draw is not None:
            _original_tools_active_draw(self, context)
        return

    layout = self.layout
    gap = _zen_tool_top_gap(context, len(items))
    if gap > 0.0:
        layout.separator(factor=gap)

    # A column child of the tools panel is stretched to the region width.
    # A left-aligned row keeps this icon column at `_ZEN_TOOL_UNITS_X`
    # instead, packed against the left edge where the glyphs already sit.
    row = layout.row(align=False)
    row.alignment = "LEFT"
    surface = row.mixar_surface(theme="ZEN")
    # align=True is load-bearing: it sets `alignnr` so C++ paints one glass
    # pane for the column instead of three separate pills.
    col = surface.column(align=True)
    col.ui_units_x = _ZEN_TOOL_UNITS_X
    col.scale_y = _ZEN_TOOL_SCALE_Y
    fallback_idname = _fallback_tool_idname()
    resolves = _tool_resolves(cls, context)
    for idname, item in items:
        col.operator(
            "wm.tool_set_by_id",
            text="",
            depress=(idname == active_idname),
            icon_value=helper._icon_value_from_icon_handle(item.icon),
        ).name = zen_tool_toggle.toggle_target(
            idname, active_idname, fallback_idname, resolves
        )


def install_view3d_header_filter():
    """Install the viewport header, tool-header & toolbar filters. Idempotent."""
    global _original_header_draw, _original_tool_header_draw
    global _original_tools_active_draw

    shading_panel = getattr(bpy.types, "VIEW3D_PT_shading", None)
    if shading_panel is not None:
        shading_panel.remove(_draw_zen_guides)
        shading_panel.append(_draw_zen_guides)

    header_cls = getattr(bpy.types, "VIEW3D_HT_header", None)
    if header_cls is None:
        _logger.warning("VIEW3D_HT_header not found; skipping header filter")
    else:
        if _original_header_draw is None:
            _original_header_draw = header_cls.draw
        header_cls.draw = _patched_header_draw

    tool_header_cls = getattr(bpy.types, "VIEW3D_HT_tool_header", None)
    if tool_header_cls is None:
        _logger.warning("VIEW3D_HT_tool_header not found; skipping tool header filter")
    else:
        if _original_tool_header_draw is None:
            _original_tool_header_draw = tool_header_cls.draw
        tool_header_cls.draw = _patched_tool_header_draw

    tools_cls = getattr(bpy.types, "VIEW3D_PT_tools_active", None)
    if tools_cls is None:
        _logger.warning("VIEW3D_PT_tools_active not found; skipping toolbar filter")
    else:
        # `draw` is inherited from ToolSelectPanelHelper; assigning here
        # shadows it on the VIEW_3D subclass only, so the image / node /
        # sequencer toolbars keep the stock draw.
        if _original_tools_active_draw is None:
            _original_tools_active_draw = tools_cls.draw
        tools_cls.draw = _patched_tools_active_draw


def uninstall_view3d_header_filter():
    """Restore the original viewport header, tool-header & toolbar draws.

    Idempotent.
    """
    global _original_header_draw, _original_tool_header_draw
    global _original_tools_active_draw

    shading_panel = getattr(bpy.types, "VIEW3D_PT_shading", None)
    if shading_panel is not None:
        shading_panel.remove(_draw_zen_guides)

    header_cls = getattr(bpy.types, "VIEW3D_HT_header", None)
    if header_cls is not None and _original_header_draw is not None:
        header_cls.draw = _original_header_draw
        _original_header_draw = None

    tool_header_cls = getattr(bpy.types, "VIEW3D_HT_tool_header", None)
    if tool_header_cls is not None and _original_tool_header_draw is not None:
        tool_header_cls.draw = _original_tool_header_draw
        _original_tool_header_draw = None

    tools_cls = getattr(bpy.types, "VIEW3D_PT_tools_active", None)
    if tools_cls is not None and _original_tools_active_draw is not None:
        tools_cls.draw = _original_tools_active_draw
        _original_tools_active_draw = None
    zen_tool_follow.forget()


classes = ()
