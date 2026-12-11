# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Canvas template strip: every template in one scrollable, faded row."""

from pathlib import Path

from mixar.modules.moodboard.core.canvas_template_fit import canvas_template_strip_items

ROOT = Path(__file__).resolve().parents[2]
SPACE_MIXIE = ROOT / "src/source/blender/editors/space_mixie"
CHROME_PY = ROOT / "src/scripts/mixar/modules/moodboard/ui/panels/canvas_chrome.py"


def _read(path):
    return path.read_text(encoding="utf-8")


def test_strip_order_is_3d_video_mesh_then_remaining_shortcuts():
    items = canvas_template_strip_items()
    assert [item[0] for item in items[:4]] == [
        'MODEL_3D', 'VIDEO_GEN', 'MESH_REFERENCE', 'IMAGE_GEN',
    ]


def test_python_draws_every_template_and_no_overflow_menu():
    source = _read(CHROME_PY)
    assert "templates_that_fit" not in source
    assert "MIXIE_MT_node_templates" not in source
    assert "icon='ADD'" not in source
    assert "for item in canvas_template_strip_items(available_templates()):" in source
    # Arrow panels page the strip through the native scroll operator.
    assert 'bl_idname = "MIXIE_PT_canvas_template_prev"' in source
    assert 'bl_idname = "MIXIE_PT_canvas_template_next"' in source
    assert source.count('"mixie.moodboard_template_scroll"') == 1
    assert "page=-1, icon='BACK'" in source and "page=1, icon='FORWARD'" in source


def test_chrome_lays_out_unbounded_and_lets_the_strip_clip():
    source = _read(SPACE_MIXIE / "mixie_draw_moodboard_chrome.cc")
    assert "MIXIE_PT_canvas_templates_compact" not in source
    assert "740 * UI_SCALE_FAC" not in source
    # Laid out from the scroll offset, at an unbounded width so fixed-width
    # buttons never squeeze, then clipped and faded by the strip module.
    assert "templates_x - int(std::lround(scroll))" in source
    assert '"MIXIE_PT_canvas_templates", layout_x, y, 1 << 15, available' in source
    assert "moodboard_template_strip_resolve(" in source
    resolve = source.index("moodboard_template_strip_resolve(")
    finish = source.index("panel_block_finish(C, block);", resolve)
    fades = source.index("moodboard_template_strip_draw_fades(region);")
    prev = source.index('"MIXIE_PT_canvas_template_prev"')
    # Fades paint over the drawn buttons, and the arrows over the fades.
    assert resolve < finish < fades < prev


def test_strip_scroll_is_clamped_clipped_and_routed_before_canvas_zoom():
    source = _read(SPACE_MIXIE / "mixie_moodboard_template_strip.cc")
    assert "std::clamp(state.scroll, 0.0f, state.scroll_max)" in source
    assert "ui::block_translate(block, state.scroll - clamped, 0.0f);" in source
    assert "ui::mixar_block_clip_set(block, clip);" in source
    # Wheel and trackpad: a priority handler ahead of View2D, passing through
    # off the strip or when nothing overflows.
    assert "WM_event_add_keymap_handler_priority(&region->runtime->handlers, keymap, 0);" in source
    assert source.count("return OPERATOR_PASS_THROUGH;") >= 3
    for event in ("WHEELDOWNMOUSE, 1", "WHEELUPMOUSE, -1", "pan.type = MOUSEPAN"):
        assert event in source
    for host in (SPACE_MIXIE / "space_mixie.cc",
                 ROOT / "src/source/blender/editors/space_view3d/view3d_moodboard_drawer.cc"):
        assert "moodboard_template_strip_handlers_add(wm, region);" in _read(host)


def test_strip_keymap_is_mirrored_in_the_addon_keyconfig():
    keymap = _read(ROOT / "src/scripts/mixar/modules/moodboard/ui/keymap.py")
    assert "'Moodboard Template Strip'" in keymap
    for event in ("'WHEELDOWNMOUSE'", "'WHEELUPMOUSE'", "'TRACKPADPAN'"):
        assert event in keymap


def test_arrow_page_is_never_replayed_onto_the_wheel():
    # Blender refills unset operator properties from the last call unless they
    # are SKIP_SAVE; an arrow's page=1 then turned every later wheel notch
    # into a page (or a no-op at the end), so scrolling "stopped working".
    source = _read(SPACE_MIXIE / "mixie_moodboard_template_strip.cc")
    register = source.split("void MIXIE_OT_moodboard_template_scroll", 1)[1]
    assert register.count("RNA_def_property_flag(prop, PROP_SKIP_SAVE);") == 2


def test_only_the_tools_rail_drops_below_the_strip_top():
    chrome = _read(SPACE_MIXIE / "mixie_draw_moodboard_chrome.cc")
    assert "const int y = host.ymax - int(metrics.padding);" in chrome
    assert "rail_y = y - int(moodboard_chrome_rail_drop(UI_SCALE_FAC));" in chrome
    assert 'draw_panel(C, region, "MIXIE_PT_canvas_tools", x, rail_y, rail);' in chrome
    assert '"MIXIE_PT_canvas_templates", layout_x, y, 1 << 15, available' in chrome


def test_every_strip_scroll_change_rehovers_the_buttons():
    # Wheel, trackpad and each eased page step move the buttons under a still
    # pointer; without a synthetic mouse-move (as upstream View2D pan posts)
    # the UI handler keeps the old button active and a click adds the
    # template that scrolled away.
    source = _read(SPACE_MIXIE / "mixie_moodboard_template_strip.cc")
    setter = source.split("static void strip_scroll_set(", 1)[1].split("\n}\n", 1)[0]
    assert "WM_event_add_mousemove(CTX_wm_window(C));" in setter
    ops = source.split("static wmOperatorStatus strip_scroll_exec(", 1)[1]
    ops = ops.split("static void strip_scroll_cancel(", 1)[0]
    # exec, the wheel/trackpad invoke and the ease timer all go through it.
    assert ops.count("strip_scroll_set(C, region, *state,") == 3
    assert "state->scroll =" not in ops and "state->scroll +=" not in ops


def test_qa_replays_reach_templates_the_strip_scrolled_away():
    qa = ROOT / "tests/qa"
    scroll = _read(qa / "moodboard_template_scroll_e2e.py")
    # The QA dump leaves `tip` empty for an operator with get_description, so
    # an arrow tooltip assertion could never pass: check the operator instead.
    assert "['tip']" not in scroll
    assert scroll.count("['op'] == SCROLL") == 2
    # Character Sheet to 3D is the strip's last template, cut off in a 1280 px
    # window: the replay pages the strip until it is whole before dragging it.
    sheet = _read(qa / "moodboard_character_sheet_workflow_e2e.py")
    drop = sheet.split("def drop_workflow(", 1)[1].split("\ndef ", 1)[0]
    assert drop.index("reveal(qa, 'MIXIE', LABEL)") < drop.index("qa.cmd('drag'")
    assert "def reveal(qa, host, label):" in scroll
    # Shift+A goes over the board the replay restored (the MIXIE editor);
    # over a plain 3D viewport it is Blender's Add menu.
    assert "open_add_menu(qa, 'MIXIE')" in sheet.split("def menu_hides_workflow(", 1)[1]
