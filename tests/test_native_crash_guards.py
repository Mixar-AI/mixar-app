# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Source-level pins for native crash guards that have no runtime test.

The C++ overlay cannot be compiled or driven from the standalone suite, so
these tests read the sources and pin the shape of each guard: the bubble
never resizes its window from inside a draw pass, every fixed-buffer slot
string read is bounded, both chat spaces null their runtime pointer on
file read, the Director timeline's static timer has an exit hook, and the
crash handler covers SIGBUS as well as SIGSEGV so a macOS protection fault
still produces a crash log instead of a bare abort().
"""

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUBBLE = ROOT / "src/source/blender/editors/space_agent_bubble/space_agent_bubble.cc"
SLOTS = ROOT / "src/source/blender/editors/space_mixie_chat/mixie_chat_slots.cc"
UI_TYPES = ROOT / "src/source/blender/editors/space_mixie_chat/mixie_chat_ui_types.hh"
SLOT_PROPS = ROOT / "src/scripts/mixar/modules/space_mixie_chat/ui/properties/chat_slot_types.py"
TIMELINE = ROOT / "src/source/blender/editors/space_view3d/view3d_director_timeline.cc"
MESSAGES = ROOT / "src/source/blender/editors/space_mixie_chat/mixie_chat_messages.cc"
SIGNALS = ROOT / "src/source/creator/creator_signals.cc"
CREATOR = ROOT / "src/source/creator/creator.cc"
UPSTREAM = Path(os.environ.get("MIXAR_UPSTREAM_DIR") or ROOT / "upstream")
UPSTREAM_SIGNALS = UPSTREAM / "source/creator/creator_signals.cc"


def _fn(src: str, name: str) -> str:
    # Match a definition, skipping forward declarations before the first body.
    match = re.search(re.escape(name) + r"\([^;{}]*\)\s*\{", src)
    assert match, name
    start = src.rindex("\n", 0, match.start())
    depth = 0
    i = src.index("{", start)
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[start:j + 1]
    raise AssertionError(name)


def test_bubble_layout_only_requests_a_resize():
    """A draw or layout callback must never resize an OS window.

    This used to pin agent_bubble_footer_region_{draw,layout} and their
    sync helper -- three statics nothing referenced, left behind when the
    island replaced the footer region. The LIVE callback that can ask for a
    resize is the island's layout pass, so guard that one instead.
    """
    src = BUBBLE.read_text(encoding="utf-8")
    # The dead footer trio must not come back.
    for gone in (
        "agent_bubble_footer_region_draw",
        "agent_bubble_footer_region_layout",
        "agent_bubble_sync_footer_window_size",
    ):
        assert gone not in src, f"{gone} is dead code; do not reintroduce it"

    layout = _fn(src, "static void agent_bubble_island_region_layout")
    assert "agent_bubble_request_resize(" in layout
    assert "bubble_force_size_and_refresh(" not in layout
    assert "Mixar_WindowForceSize" not in layout
    assert "ED_screen_refresh(" not in layout

    # Requesting only records and notifies; the listener applies it later.
    request = _fn(src, "static void agent_bubble_request_resize")
    # A null reference bypasses the NC_SPACE per-area filter in wm_event_do_notifiers.
    # NC_WINDOW also forces unrelated regions (including rendered View3Ds) to redraw.
    assert "WM_event_add_notifier(C, NC_SPACE | ND_SPACE_AGENT_BUBBLE, nullptr);" in request
    assert "NC_WINDOW" not in request
    assert "g_bubble_pending_resize_height = target_height;" in request
    assert "Mixar_WindowForceSize" not in request and "ED_screen_refresh" not in request


def test_the_conversation_resize_measures_the_window_in_logical_units():
    """wmWindow::sizex/sizey are physical pixels on Windows, so at 200% scaling the
    empty island already read taller than the conversation height and never grew;
    below that its width was scaled twice (mixar-backend#2464)."""
    src = BUBBLE.read_text(encoding="utf-8")
    for name in ("agent_bubble_island_region_layout", "agent_bubble_footer_region_listener"):
        body = re.sub(r"/\*.*?\*/", "", _fn(src, f"static void {name}"), flags=re.S)
        assert "Mixar_WindowGetContentSize(win->runtime->ghostwin, &width, &height)" in body
        assert "win->sizex" not in body and "win->sizey" not in body


def test_bubble_resize_is_applied_from_the_footer_listener_by_tagging():
    src = BUBBLE.read_text(encoding="utf-8")
    assert "art->listener = agent_bubble_footer_region_listener;" in src
    listener = _fn(src, "static void agent_bubble_footer_region_listener")
    assert listener.index("win->runtime->ghostwin != g_bubble_ghostwin") < listener.index(
        "g_bubble_pending_resize_height = 0;"
    )
    assert "bubble_apply_window_size(\n      nullptr, nullptr, win" in listener
    # The tagging lives one level down: bubble_apply_window_size force-sizes
    # and delegates the write to bubble_write_window_size, which the Scribble
    # pad's re-seat also uses (it must not force-size).
    assert "bubble_write_window_size(C, wm, w, ghostwin, width, height);" in _fn(
        src, "static void bubble_apply_window_size"
    )
    write = _fn(src, "static void bubble_write_window_size")
    # Without a context the screen is tagged; ED_screen_ensure_updated refreshes.
    assert "screen->do_refresh = true;" in write
    assert "if (C != nullptr && wm != nullptr) {\n      ED_screen_refresh(C, wm, w);" in write
    # develop's operator exec resized inline (/*from_draw=*/false). The island
    # renders attachments in the composer chip row and sizes for nothing, so the
    # guard here is stronger: that operator must not resize at all.
    exec_fn = _fn(src, "static wmOperatorStatus mixar_bubble_sync_attachment_size_exec")
    assert "bubble_force_size_and_refresh(" not in exec_fn
    assert "agent_bubble_sync_footer_window_size(" not in exec_fn


def test_slot_string_reads_are_bounded():
    src = SLOTS.read_text(encoding="utf-8")
    raw = re.findall(r"RNA_property_string_get\(&(\w+), (g_\w+\.\w+), (\S+)\);", src)
    # Only length-guarded fixed-id reads may stay raw (bubble_id / todo.id
    # style, each behind an explicit `< sizeof` check).
    for _ptr, prop, dst in raw:
        assert prop in ("g_todo_props.item_id",), (prop, dst)
    for field in ("label", "value", "image"):
        assert f"read_rna_string_bounded(&action_ptr, g_action_props.{field}, action.{field}, sizeof(action.{field}))" in src
    assert "read_rna_string_bounded(&todo_ptr, g_todo_props.text, todo.text, sizeof(todo.text))" in src
    for field in ("url", "alt", "caption", "thumbnail_url", "local_path"):
        assert f"read_rna_string_bounded(&image_ptr, g_image_props.{field}, img.{field}, sizeof(img.{field}))" in src


def test_image_slot_local_path_maxlen_mirrors_the_c_buffer():
    props = SLOT_PROPS.read_text(encoding="utf-8")
    block = props[props.index("local_path: StringProperty("):]
    block = block[: block.index("\n    )")]
    m = re.search(r"maxlen=(\d+)", block)
    assert m, "local_path must declare a maxlen"
    types = UI_TYPES.read_text(encoding="utf-8")
    c = re.search(r"char local_path\[(\d+)\];", types)
    assert c and int(m.group(1)) == int(c.group(1))


def test_chat_spaces_null_runtime_on_read():
    for path, struct in ((BUBBLE, "SpaceAgentBubble"),):
        src = path.read_text(encoding="utf-8")
        assert "st->blend_read_data = " in src
        name = re.search(r"static void (\w+_blend_read_data)\(", src).group(1)
        read = _fn(src, "static void " + name)
        assert struct in read and "->runtime = nullptr;" in read


def test_director_timeline_timer_has_a_region_exit():
    src = TIMELINE.read_text(encoding="utf-8")
    assert "art->exit = director_timeline_region_exit;" in src
    exit_fn = _fn(src, "static void director_timeline_region_exit")
    assert "WM_event_timer_remove(wm, nullptr, g_playback_redraw_timer);" in exit_fn
    assert "g_playback_redraw_timer = nullptr;" in exit_fn


def test_code_copy_collector_forgets_a_freed_runtime():
    src = MESSAGES.read_text(encoding="utf-8")
    free_fn = _fn(src, "void mixie_chat_free_runtime")
    assert free_fn.index("mixie_chat_code_hits_forget(rt);") < free_fn.index("MEM_delete(rt);")


def test_crash_handler_covers_sigbus_as_well_as_sigsegv():
    """A protection fault must reach Blender's crash handler.

    Upstream registers ``sig_handle_crash_fn`` for SIGSEGV only. A wild
    pointer that lands on a *protected* rather than an unmapped page raises
    SIGBUS instead, which on Apple Silicon is the common case: the kernel
    reserves a 384 GB PROT_NONE range that garbage pointers routinely fall
    into. Without this registration the fault reached BLI_mmap's SIGBUS
    handler, which had no previous handler to chain to and called abort(),
    so the session died with no .crash.txt, no native backtrace and no
    Python backtrace.
    """
    src = SIGNALS.read_text()
    setup = _fn(src, "void main_signal_setup")

    # Both live in the POSIX branch, inside the --disable-crash-handler gate.
    guard = setup.index("if (app_state.signal.use_crash_handler)")
    win = setup.index("#  ifdef WIN32", guard)
    posix = setup.index("#  else", win)
    endif = setup.index("#  endif", posix)
    posix_branch = setup[posix:endif]
    assert "signal(SIGSEGV, sig_handle_crash_fn);" in posix_branch
    assert "signal(SIGBUS, sig_handle_crash_fn);" in posix_branch


def test_crash_handler_is_registered_before_any_file_is_read():
    """BLI_mmap chains to whoever held SIGBUS first.

    BLI_mmap installs its own SIGBUS handler on the first memory-mapped
    .blend read and falls back to the handler it displaced. Registering from
    main_signal_setup(), which runs before WM_init and so before any file is
    read, keeps mapped-file fault recovery in charge of its own faults and
    hands us only the ones it does not own. Reversing that order would
    clobber it.
    """
    creator = CREATOR.read_text()
    assert "main_signal_setup();" in creator
    assert creator.index("main_signal_setup();") < creator.index("WM_init(")


def test_signals_overlay_tracks_the_pinned_upstream():
    """The overlay is upstream's file plus one registration, nothing else.

    A stale copy of this file (an older Blender's version laid over a newer
    pin) silently drops upstream fixes to the crash handler, so the overlay
    must differ from the pinned upstream only by its SPDX line and the
    SIGBUS block.
    """
    if not UPSTREAM_SIGNALS.exists():
        pytest.skip("upstream submodule not checked out")
    overlay = SIGNALS.read_text()
    upstream = UPSTREAM_SIGNALS.read_text()
    overlay = overlay.replace(
        " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n", "", 1
    )
    for call in (
        "  /* MIXAR: CPU, registers and the other threads' stacks (Windows). */\n"
        "  mixar_crash_state_write(fp, os_info);\n",
        "      /* MIXAR: the other threads' stacks, before anything slow. */\n"
        "      mixar_crash_state_capture();\n",
    ):
        assert overlay.count(call) == 1
        overlay = overlay.replace(call, "")
    overlay = re.sub(
        r"    /\* MIXAR:.*?\*/\n    signal\(SIGBUS, sig_handle_crash_fn\);\n",
        "",
        overlay,
        count=1,
        flags=re.DOTALL,
    )
    overlay = overlay.replace(
        '#  include "mixar_crash_info.h" /* MIXAR: crash symbolication block. */\n', "", 1
    )
    overlay = re.sub(
        r"  /\* MIXAR: images, debug ids.*?\*/\n  mixar_crash_info_write\(fp, os_info\);\n",
        "",
        overlay,
        count=1,
        flags=re.DOTALL,
    )
    assert overlay == upstream


ACTION_ITERATORS = ROOT / "src/source/blender/animrig/intern/action_iterators.cc"
WM_FILES = ROOT / "src/source/blender/windowmanager/intern/wm_files.cc"
MODULES = ROOT / "src/scripts/mixar/modules"


def test_action_slot_iterators_ensure_a_fresh_armature_pose():
    """``NlaStrip.action_slot`` on a fresh ``bpy.data.objects.new()`` armature
    walked ``object.pose->chanbase`` with no pose and segfaulted (cs-go-3 run,
    28 Oct). Both iterators must create the missing pose before walking it."""
    src = ACTION_ITERATORS.read_text()
    assert src.count("object.pose->chanbase") == 2
    assert src.count("BKE_pose_ensure(nullptr, &object, arm, /*do_id_user=*/DEG_is_original(&object));") == 2
    for body in src.split("object.pose->chanbase")[:-1]:
        assert "BKE_pose_ensure(nullptr, &object, arm, /*do_id_user=*/DEG_is_original(&object));" in body


def test_autosave_runs_under_the_passive_agent_modals():
    """The agent viewport lock and undo shield are modal for a whole turn; an
    autosave that waits on every modal operator never ran during a turn."""
    body = _fn(WM_FILES.read_text(), "void wm_autosave_timer")
    assert "!wm_autosave_modal_op_is_passive(handler->op)" in body
    passive = re.search(r"passive_idnames\[\] = \{(.*?)\};", WM_FILES.read_text(), re.S).group(1)
    idnames = re.findall(r'"([A-Z0-9_]+)_OT_(\w+)"', passive)
    assert {"MIXAR_OT_agent_viewport_block", "MIXIE_CHAT_OT_undo_shield",
            "MIXAR_OT_credits_banner"} <= {f"{p}_OT_{n}" for p, n in idnames}
    py = "\n".join(p.read_text() for p in MODULES.rglob("*.py"))
    cc = "\n".join(p.read_text(errors="ignore") for p in WM_FILES.parents[2].rglob("*.cc"))
    for prefix, name in idnames:
        # A Python operator `mixar.agent_viewport_block` is `MIXAR_OT_agent_viewport_block`
        # in C++; a rename on either side would silently starve autosave again.
        # The tour's bl_idname is a constant (`OP_TOUR`); native ones are C idnames.
        assert (f'bl_idname = "{prefix.lower()}.{name}"' in py
                or f'"{prefix.lower()}.{name}"' in py
                or f'ot->idname = "{prefix}_OT_{name}"' in cc), (prefix, name)


def test_crash_log_gets_the_symbolication_block_after_the_backtrace():
    """Every crash log carries images, debug ids and raw frame addresses.

    The block goes after Blender's own backtrace and before the Python
    backtrace, so older readers that stop at "# Python backtrace" still parse
    the log, and it is written for every platform (``os_info`` is the
    Windows exception context).
    """
    src = SIGNALS.read_text()
    generate = _fn(src, "static void crashlog_file_generate")
    backtrace = generate.index("BLI_system_backtrace_with_os_info(fp, os_info);")
    block = generate.index("mixar_crash_info_write(fp, os_info);")
    python = generate.index("BPY_python_backtrace(fp);")
    assert backtrace < block < python
    cmake = (ROOT / "src/source/creator/CMakeLists.txt").read_text()
    assert "mixar_crash_info.cc" in cmake


def test_crash_log_ends_with_the_process_state():
    """The threads are captured before anything slow and written after all else.

    Late capture shows where the other threads went, not where they were. The
    block goes last so a fault while writing it costs nothing else in the log.
    """
    src = SIGNALS.read_text()
    generate = _fn(src, "static void crashlog_file_generate")
    assert (generate.index("BPY_python_backtrace(fp);")
            < generate.index("mixar_crash_state_write(fp, os_info);")
            < generate.index("fclose(fp);"))
    handler = src[src.index("windows_exception_handler(EXCEPTION_POINTERS"):]
    assert (handler.index("mixar_crash_state_capture();")
            < handler.index("BLI_windows_exception_print_message(ExceptionInfo);"))


def test_nothing_runs_between_suspending_and_resuming_a_thread():
    """A suspended thread may hold the heap, loader or stdio lock."""
    src = (ROOT / "src/source/creator/mixar_crash_info.cc").read_text()
    capture = _fn(src, "void capture_thread")
    held = capture[capture.index("SuspendThread(thread)"):capture.index("ResumeThread(thread);")]
    assert re.findall(r"\b(\w+)\(", held) == ["SuspendThread", "DWORD", "copy_suspended_thread"]
    copy = _fn(src, "bool copy_suspended_thread")
    for call in ("printf", "malloc", "RtlLookupFunctionEntry", "GetModuleHandle", "OpenThread"):
        assert call not in copy


def test_redo_hud_defers_layout_without_gpu_context():
    """Closing another window can clear the GPU context before operator finish."""
    path = ROOT / "src/source/blender/editors/interface/regions/interface_region_hud.cc"
    source = path.read_text(encoding="utf-8")
    ensure = _fn(source, "ED_area_type_hud_ensure")
    assert re.search(
        r"ED_region_tag_redraw\(region\);.*"
        r"if \(region->runtime->visible && GPU_context_active_get\(\) != nullptr\) \{"
        r"[^{}]*hud_region_layout\(C, region\);",
        ensure, re.S,
    )
    assert "art->layout = hud_region_layout;" in _fn(source, "ED_area_type_hud")


def test_library_append_resolves_duplicate_names_once_per_type():
    source = (ROOT / "src/source/blender/python/intern/bpy_library_load.cc").read_text()
    body = source[source.index("static PyObject *bpy_lib_exit("):]
    loop = body.index("while ((idcode =")
    enqueue = body.index("BKE_blendfile_link_append_context_item_add(")
    assert loop < body.index("first_index.emplace(item_idname, i)") < enqueue
    assert re.search(r"if \(!inserted\)\s*\{\s*duplicates.emplace\(idcode,.*?;\s*continue;",
                     body[:enqueue])
    resolved = body.index("BKE_blendfile_link_append_context_item_foreach(")
    assert resolved < body.index("duplicates.equal_range(idcode)")
    # Replacing a name can run Python code that shrinks the list: no unchecked access here.
    copy = body[body.index("duplicates.equal_range(idcode)"):]
    copy = copy[:copy.index("BKE_blendfile_link_append_context_free(")]
    assert "PyList_GetItem(ls, first)" in copy and "PyList_GET_ITEM" not in copy
    assert re.search(r"resolved == nullptr \|\| PyList_SetItem\(.*?\) == -1", copy)
