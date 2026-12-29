# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the move-only rule of the window size/move handler in
`src/source/blender/windowmanager/intern/wm_window.cc`.

Upstream answers every change of a window's position or size with
`NC_SCREEN | NA_EDITED` and `NC_WINDOW | NA_EDITED`. Both reach every window, so
each screen is refreshed and every region of every window redrawn. A drag of
the Agent island or pill is a stream of position changes, and the pill is
re-seated on each island move, so one step of a drag redrew the main window's
3D viewport twice and the window fell behind the pointer.

A change of position alone now posts neither notifier. The pass that follows
still runs, because a Win32 title-bar move does not return to the main loop.
The running app is covered by `tests/qa/bubble_window_move_redraw_e2e.py`."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WM_WINDOW = ROOT / "src/source/blender/windowmanager/intern/wm_window.cc"


def _code(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def _source() -> str:
    return _code(WM_WINDOW.read_text(encoding="utf-8"))


def _handler() -> str:
    code = _source()
    start = code.index("case GHOST_kEventWindowSize:\n    case GHOST_kEventWindowMove: {")
    return code[start:code.index("case GHOST_kEventWindowDPIHintChanged:", start)]


def _braced(text: str, opener: str) -> str:
    """The body of the block that `opener` (ending in `{`) starts."""
    start = text.index(opener) + len(opener)
    depth = 1
    for index in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return text[start:index]
    raise AssertionError(f"unbalanced block after {opener!r}")


def test_move_only_compares_size_and_ignores_the_event_type():
    code = _source()
    helper = _braced(
        code,
        "static bool wm_window_change_is_move_only(const wmWindow *win, "
        "const int size_before[2])\n{",
    )
    assert re.sub(r"\s+", " ", helper).strip() == (
        "return win->sizex == size_before[0] && win->sizey == size_before[1];"
    )
    # X11 reports a moved window as a size event, so the type must not decide.
    assert "GHOST_kEvent" not in helper


def test_size_is_read_before_the_window_is_updated():
    handler = _handler()
    before = handler.index("const int size_before[2] = {win->sizex, win->sizey};")
    update = handler.index("if (wm_window_update_size_position(win)) {")
    decided = handler.index(
        "const bool move_only = wm_window_change_is_move_only(win, size_before);"
    )
    assert before < update < decided
    assert handler.count("wm_window_update_size_position(win)") == 1


def test_a_move_posts_no_refresh_or_redraw():
    handler = _handler()
    refresh = _braced(handler, "if (!move_only) {")
    for statement in (
        "wm_window_make_drawable(wm, win);",
        "BKE_icon_changed(screen->id.icon_id);",
        "WM_event_add_notifier_ex(wm, win, NC_SCREEN | NA_EDITED, screen);",
        "WM_event_add_notifier_ex(wm, win, NC_WINDOW | NA_EDITED, win);",
    ):
        assert statement in refresh, statement
        assert handler.count(statement) == 1, f"{statement} must not also run for a move"
    regular = _braced(refresh, "if (!Mixar_window_has_agent_bubble(win)) {")
    assert "NC_WINDOW | NA_EDITED, win" in regular
    assert "NC_SCREEN" not in regular
    assert handler.count("WM_event_add_notifier") == 2


def test_the_inline_pass_still_runs_for_a_move():
    handler = _handler()
    refresh_end = handler.index("if (!move_only) {") + len(
        "if (!move_only) {" + _braced(handler, "if (!move_only) {")
    )
    tail = handler[refresh_end:]
    assert "move_only" not in tail, "nothing after the refresh may depend on move_only"
    assert re.search(
        r"#if defined\(__APPLE__\) \|\| defined\(WIN32\).*?"
        r"g_mixar_resize_dispatch_depth\+\+;.*?"
        r'Mixar_StallScope stall_scope\("os_resize", wm_stall_screen_name\(win\)\);\s*'
        r"wm_window_timers_process\(C, &dummy_sleep_ms\);\s*"
        r"wm_event_do_handlers\(C\);\s*"
        r"wm_event_do_notifiers\(C\);\s*"
        r"wm_draw_update\(C\);.*?"
        r"g_mixar_resize_dispatch_depth--;\s*#endif",
        tail,
        re.S,
    )


# A move that changes the display's colour state (Windows) ------------------
#
# A moved window asks for no redraw, and the end of a title-bar move sends the
# window manager no event. The Vulkan swap-chain reads the window's HDR state
# when it presents, so GHOST asks for a redraw of the one window whose state a
# move changed. No HDR display is available to QA: these pin the source.

WIN32 = ROOT / "src/intern/ghost/intern/GHOST_SystemWin32.cc"
UPDATE = "system->pushEvent(processWindowEvent(GHOST_kEventWindowUpdate, window));"


def _win32() -> str:
    return _code(WIN32.read_text(encoding="utf-8"))


def test_hdr_helper_reports_a_change_of_any_field():
    helper = _braced(_win32(), "static bool mixar_update_hdr_info(GHOST_WindowWin32 *window)\n{")
    before = helper.index("const GHOST_WindowHDRInfo before = window->getHDRInfo();")
    update = helper.index("window->updateHDRInfo();")
    after = helper.index("const GHOST_WindowHDRInfo after = window->getHDRInfo();")
    assert before < update < after
    for field in ("hdr_enabled", "wide_gamut_enabled", "sdr_white_level"):
        assert f"before.{field} != after.{field}" in helper, field


def test_the_end_of_a_title_bar_move_redraws_a_window_whose_hdr_state_changed():
    end = _braced(_win32(), "case WM_EXITSIZEMOVE: {")
    assert "window->in_live_resize_ = 0;" in end
    assert "const bool needs_paint = window->paint_pending_after_resize_;" in end
    assert end.index("window->paint_pending_after_resize_ = false;") < end.index("mixar_update_hdr_info")
    assert _braced(end, "if (mixar_update_hdr_info(window) || needs_paint) {").strip() == UPDATE
    assert "window->updateHDRInfo();" not in end


def test_a_programmatic_move_redraws_a_window_whose_hdr_state_changed():
    move = _braced(_win32(), "case WM_MOVE: {")
    settled = _braced(move, "else {")
    assert "event = processWindowEvent(GHOST_kEventWindowMove, window);" in settled
    assert _braced(settled, "if (mixar_update_hdr_info(window)) {").strip() == UPDATE
    assert "window->updateHDRInfo();" not in move


def test_the_redraw_request_reaches_only_the_moved_window():
    update = _braced(_source(), "case GHOST_kEventWindowUpdate: {")
    assert "WM_event_add_notifier_ex(wm, win, NC_WINDOW, win);" in update


def test_only_an_explicit_window_reference_limits_delivery():
    source = WM_WINDOW.with_name("wm_event_system.cc")
    code = " ".join(_code(source.read_text(encoding="utf-8")).split())
    guard = (
        "if (note->category == NC_WINDOW && note->window && "
        "note->reference == note->window && note->window != &win) { continue; }"
    )
    assert code.index(guard) < code.index("ED_screen_do_listen(C, note);")
