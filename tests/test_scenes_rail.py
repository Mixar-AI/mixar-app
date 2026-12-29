# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Scene tab rail: vertical scene tabs floating on the viewport's left edge.

Source-level pins (the native rail cannot run outside Blender); the live
behaviour is replayed by tests/qa/scenes_rail_e2e.py.
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
EDITORS = ROOT / "src/source/blender/editors"
VIEW3D = EDITORS / "space_view3d"
ED_HEADER = (EDITORS / "include/ED_scenes_drawer.hh").read_text(encoding="utf-8")
RAIL = (VIEW3D / "view3d_scenes_rail.cc").read_text(encoding="utf-8")
INPUT = (VIEW3D / "view3d_scenes_rail_input.cc").read_text(encoding="utf-8")
REGION = (VIEW3D / "view3d_scenes_drawer.cc").read_text(encoding="utf-8")
CMAKE = (VIEW3D / "CMakeLists.txt").read_text(encoding="utf-8")
AREA = (EDITORS / "screen/area.cc").read_text(encoding="utf-8")
QUERY = (EDITORS / "screen/area_query.cc").read_text(encoding="utf-8")
MODULES = ROOT / "src/scripts/mixar/modules"
KEYMAP = (MODULES / "space_mixie_chat/ui/scene_tabs_keymap.py").read_text(encoding="utf-8")
WORKFLOW = MODULES / "workflow"

RETIRED = (
    "view3d_scenes_drawer_draw.cc", "view3d_scenes_drawer_draw_widgets.cc",
    "view3d_scenes_drawer_ops.cc", "view3d_scenes_drawer_ops_cards.cc",
    "view3d_scenes_drawer_resize.cc", "view3d_scenes_drawer_selection.cc",
    "view3d_scenes_drawer_state.cc", "view3d_scenes_drawer_thumbs.cc",
    "view3d_scenes_drawer_motion.hh", "view3d_scenes_drawer_srgb.hh",
)


def _fn(src, signature):
    start = src.index(signature)
    return src[start:src.index("\n}\n", start)]


def _define(name):
    return float(re.search(rf"#define {name} (-?[\d.]+)f?", ED_HEADER).group(1))


# --- the Scenes panel is gone ------------------------------------------------

def test_the_old_scenes_panel_is_removed():
    for name in RETIRED:
        assert not (VIEW3D / name).exists(), name
        assert name not in CMAKE, name
    assert not (EDITORS / "interface/mixar/scenes_toggle.cc").exists()
    assert not (MODULES / "space_mixie_chat/core/scene_tab_snapshot.py").exists()
    # No Ctrl+` toggle, no panel operators, no slide state.
    native = REGION + RAIL + INPUT
    for gone in ("scenes_drawer_toggle", "scenes_drawer_reveal", "scenes_drawer_edge",
                 "scenes_drawer_selection", "ACCENTGRAVE", "slide"):
        assert gone not in native, gone
    assert "ACCENT_GRAVE" not in KEYMAP and "scenes_drawer_toggle" not in KEYMAP
    handlers = (EDITORS / "interface/interface_handlers.cc").read_text(encoding="utf-8")
    assert "VIEW3D_OT_scenes_drawer_toggle" not in handlers
    props = (MODULES / "space_mixie_chat/ui/properties/scene_tabs_props.py").read_text(
        encoding="utf-8")
    assert "mixar_scenes_drawer_amount" not in props and "_drawer_tick" not in props


def test_the_toolbar_has_no_scenes_toggle():
    controls = (WORKFLOW / "ui/headers/zen_scene_controls.py").read_text(encoding="utf-8")
    header = (WORKFLOW / "ui/headers/view3d_header_filter.py").read_text(encoding="utf-8")
    assert "scenes_drawer_toggle" not in controls + header
    layout = (WORKFLOW / "core/zen_toolbar_layout.py").read_text(encoding="utf-8")
    assert "LEFT_BASE_PX = 164.0" in layout


# --- the rail region ---------------------------------------------------------

def test_the_rail_is_a_fixed_width_floating_strip():
    sync = _fn(REGION, "static void rail_size_sync(")
    assert "VIEW3D_SCENES_RAIL_WIDTH" in sync and "RGN_FLAG_HIDDEN" in sync
    assert _define("VIEW3D_SCENES_RAIL_WIDTH") > _define("VIEW3D_SCENES_RAIL_TAB_W")
    assert "region->regiontype == VIEW3D_SCENES_DRAWER_REGION_TYPE) {\n    region->overlap = true;" in AREA
    assert "view3d_scenes_rail_contains_xy(region, event_xy)" in QUERY
    draw = _fn(RAIL, "void view3d_scenes_drawer_region_draw(")
    assert "GPU_clear_color(0.0f, 0.0f, 0.0f, 0.0f);" in draw
    assert "ED_region_draw_cb_draw(C, region, REGION_DRAW_POST_PIXEL);" in draw
    assert "view3d_scenes_rail_input.cc" in CMAKE


def test_only_the_tabs_take_presses():
    contains = _fn(ED_HEADER, "inline bool view3d_scenes_drawer_contains_xy(")
    assert "view3d_scenes_rail_contains_xy(region, xy)" in contains
    click = _fn(INPUT, "wmOperatorStatus view3d_scenes_rail_click(")
    assert click.index("VIEW3D_SCENES_RAIL_HIT_NONE") < click.index("KM_DBL_CLICK")
    assert "return OPERATOR_PASS_THROUGH;" in click


def test_plus_follows_the_last_tab():
    draw = _fn(RAIL, "void view3d_scenes_drawer_region_draw(")
    assert "list_top - content_h" in draw
    assert draw.index("content_h +=") < draw.index("rctf plus =")


def test_tabs_are_folder_tabs_with_slanted_ends():
    draw = _fn(RAIL, "void view3d_scenes_drawer_region_draw(")
    assert draw.count("view3d_scenes_rail_draw_tab(") == 2, "the tabs and the +"
    shape = (VIEW3D / "view3d_scenes_rail_shape.cc").read_text(encoding="utf-8")
    assert "const float y = cut -" in shape, "the ends slant in"
    assert re.search(r"CORNER = [\d.]+f;", shape) and "CORNER * UI_SCALE_FAC" in shape, "soft corners"
    assert "draw_roundbox" not in shape, "a folder tab, not a pill"
    # A label's text leaves blending off; the next tab must turn it back on.
    assert shape.index("GPU_blend(GPU_BLEND_ALPHA);") < shape.index("immBegin(")
    assert "view3d_scenes_rail_shape.cc" in CMAKE
    moodboard = (EDITORS / "include/ED_moodboard_drawer.hh").read_text(encoding="utf-8")
    grip_w = float(re.search(r"GRIP_WIDTH ([\d.]+)f", moodboard).group(1))
    assert _define("VIEW3D_SCENES_RAIL_TAB_W") == grip_w
    assert "MIXAR_THEME_LOAD(green, Selected);" in draw


def test_active_tab_is_the_n_panel_grey_and_the_others_faded():
    active = re.search(r"ACTIVE_FILL\[4\] = \{([^}]*)\}", RAIL).group(1)
    idle = re.search(r"IDLE_FILL\[4\] = \{([^}]*)\}", RAIL).group(1)

    def rgba(text):
        return [eval(v.replace("f", "")) for v in text.split(",")]

    a, i = rgba(active), rgba(idle)
    assert sum(a[:3]) > sum(i[:3]), "the active tab is the lighter grey"
    assert a[3] == 1.0 and i[3] < 1.0, "the others are faded"
    assert max(a[:3]) - min(a[:3]) < 0.02 and max(i[:3]) - min(i[:3]) < 0.02, "greys"


# --- what a click does -------------------------------------------------------

def test_plus_adds_a_tab_switches_x_deletes_double_click_renames():
    click = _fn(INPUT, "wmOperatorStatus view3d_scenes_rail_click(")
    for op in ("MIXIE_CHAT_OT_new_scene_tab", "MIXIE_CHAT_OT_switch_scene_tab",
               "MIXIE_CHAT_OT_rename_scene_tab", "MIXIE_CHAT_OT_delete_scene_tabs"):
        assert f'"{op}"' in click, op
    # Delete goes through its Yes/No dialog, keyed by session uid.
    delete = click[click.index('"MIXIE_CHAT_OT_delete_scene_tabs"'):]
    assert "InvokeDefault" in delete[:120] and '"scene_uids"' in delete[:200]
    assert "!runtime->cards[hit].is_active" in click
    # The last scene has no x.
    assert "const bool closable = runtime->cards.size() > 1;" in RAIL
    assert "RIGHTMOUSE" not in RAIL + INPUT + REGION + KEYMAP


def test_the_keymap_is_mirrored_in_the_addon_keyconfig():
    keymap = _fn(REGION, "void view3d_scenes_drawer_keymap(")
    for op in ("VIEW3D_OT_scenes_drawer_click", "VIEW3D_OT_scenes_drawer_hover",
               "VIEW3D_OT_scenes_drawer_scroll"):
        assert op in keymap
    assert "KM_DBL_CLICK" in keymap
    for line in ("'view3d.scenes_drawer_click', 'LEFTMOUSE', 'PRESS', any=True",
                 "'view3d.scenes_drawer_click', 'LEFTMOUSE', 'DOUBLE_CLICK', any=True",
                 "'view3d.scenes_drawer_hover', 'MOUSEMOVE', 'ANY'"):
        assert line in KEYMAP, line


def test_the_rail_keeps_the_arrow_cursor():
    register = _fn(REGION, "void view3d_scenes_drawer_region_register(")
    assert "art->cursor" not in register


# --- the tools stay put ------------------------------------------------------

def test_tools_move_only_when_the_tabs_reach_them():
    assert "*winrct = winrct_before;" in AREA
    assert "runtime->rail_push_tools" in _fn(AREA, "static bool mixar_scenes_rail_pushes_tools(")
    fix = _fn(AREA, "static void region_overlap_fix(")
    assert fix.count("if (mixar_is_scenes_rail(area, region_iter)) {") == 2
    push = _fn(RAIL, "void rail_tools_push_update(")
    assert "ui::mixar_region_buttons_bounds(tools, &bounds)" in push
    # Decided by the draw, applied by the region listener (a draw pass's tags
    # are wiped).
    assert "runtime->rail_layout_pending = true;" in push
    listener = _fn(INPUT, "void view3d_scenes_rail_listener(")
    assert "ED_area_tag_region_size_update(params->area, tools);" in listener
    assert "view3d_scenes_rail_listener(params);" in _fn(REGION, "static void rail_region_listener(")
    bounds = (EDITORS / "interface/interface_mixar_zen_chrome.cc").read_text(encoding="utf-8")
    body = _fn(bounds, "bool mixar_region_buttons_bounds(")
    assert "ButtonType::Sepr" in body, "spacers (the pill's centring gap) are not chrome"


def test_tools_without_buttons_yet_are_measured_again():
    """The rail draws before the tools, so on a screen's first draw (switching
    to an Engine workspace) the tools have no buttons yet. The rail must look
    again on a later frame instead of leaving the tools over it until a
    resize redraws everything."""
    push = _fn(RAIL, "void rail_tools_push_update(")
    assert "else if (tools_shown) {" in push
    retry = push[push.index("else if (tools_shown) {"):]
    assert "runtime->rail_push_retries--;" in retry
    assert "WM_main_add_notifier(NC_SPACE | ND_SPACE_SCENES_DRAWER, nullptr);" in retry
    # Bounded, and re-armed once the tools could be measured.
    assert "runtime->rail_push_retries = 3;" in push
    assert "int rail_push_retries = 3;" in (EDITORS / "include/ED_scenes_drawer.hh").read_text(
        encoding="utf-8")
    # The notification reaches the rail's listener, which redraws it.
    listener = _fn(REGION, "static void rail_region_listener(")
    assert "ND_SPACE_SCENES_DRAWER" in listener


def test_the_active_tab_is_scrolled_into_view_when_it_changes():
    draw = _fn(RAIL, "void view3d_scenes_drawer_region_draw(")
    assert "card.scene_uid != runtime->rail_revealed_uid" in draw
    assert draw.index("rail_revealed_uid") < draw.index("std::clamp(runtime->rail_scroll")


def test_a_tab_target_is_its_label_part():
    qa = (VIEW3D / "view3d_scenes_drawer_qa.cc").read_text(encoding="utf-8")
    assert "label.ymax = std::min(label.ymax, runtime->rail_close_rects[i].ymin - 1);" in qa
