# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Viewport feedback and the shared chat and historical mark contracts."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src/scripts/mixar/modules"
CHAT_OPS = SRC / "space_mixie_chat/ui/operators/chat_ops.py"


def source(path):
    return (REPO / path).read_text()


class TestIndependentScribbleTools:
    """Handwriting over the chat becomes text, ink over the viewport becomes
    marks, with independent lifetimes and a shared Send flush. Pinned at the source
    level because every seam here is a Blender operator or a wmTimer."""

    MODAL = "src/scripts/mixar/modules/scribble_mark/ui/operators/feedback_ops.py"
    BRIDGE = "src/scripts/mixar/modules/scribble_mark/core/chat_bridge.py"
    LIFECYCLE = "src/scripts/mixar/modules/scribble_mark/ui/mark_lifecycle.py"
    INK = "src/scripts/mixar/modules/space_mixie_chat/core/scribble.py"
    HEADERS = (
        "src/scripts/mixar/modules/agent_bubble/ui/header.py",
    )

    def test_annotation_and_handwriting_have_distinct_controls(self):
        for header in self.HEADERS:
            text = source(header)
            assert text.count("mixar.viewport_feedback") == 1, header
            assert text.count("mixie_chat.ink_toggle") == 1, header

    def test_both_surfaces_use_the_same_modal(self):
        for header in (*self.HEADERS, SRC / 'workflow/ui/headers/view3d_header_filter.py'):
            text = source(header)
            assert 'mixar.viewport_feedback' in text
            assert 'mixar_feedback_armed' in text
            assert 'mixar.scribble_toggle' not in text
        assert "mixar.viewport_feedback" not in source(SRC / 'context_folder/ui/menus/attach_menu.py')

    def test_the_freeze_passes_timer_events_through(self):
        text = source(self.MODAL)
        timer = text[text.index("if event.type == 'TIMER':\n"):text.index("event.type in navigation.NAVIGATION")]
        assert "return {'PASS_THROUGH'}" in timer

    def test_all_drawing_keys_are_scoped_to_viewport(self):
        text = source(self.MODAL)
        modal = text[text.index("def _handle"):]
        gate = modal.index("if not inside and not self.ink.drawing:")
        for key in ('prompt_input.handle', "event.type == 'TAB'"):
            assert modal.index(key) > gate
        assert modal.index("event.type == 'ESC'") < gate


    def test_freeze_lifetime_does_not_follow_handwriting(self):
        text = source(self.MODAL)
        assert "_ink_linked" not in text
        assert "scribble_mode.close_ink" not in text
        assert "scribble_mode.ink_open" not in text

    def test_the_send_waits_for_handwriting_before_the_empty_check(self):
        """A prompt written entirely by hand is EMPTY until its last batch
        lands; bouncing it as empty throws away what the user wrote."""
        text = source(CHAT_OPS)
        execute = text[text.index("def execute"):]
        assert execute.index("flush_pending_ink") < execute.index("Cannot send empty message")
        assert execute.index("defer_until_idle") < execute.index("Cannot send empty message")

    def test_the_send_leaves_both_halves(self):
        text = source(self.BRIDGE)
        body = text[text.index("def finish_send"):]
        assert "scribble_mode.disarm" in body
        assert "mixar_feedback_armed = False" not in body, "the coordinator owns the flag"

    def test_closing_the_canvas_converts_first(self):
        text = source(self.INK)
        body = text[text.index("def close_canvas"):]
        assert body.index("flush_pending_ink()") < body.index("mixie_chat_ink_visible = False")

    def test_a_file_load_drops_the_recognition_queue(self):
        assert "scribble.reset_state()" in source(self.LIFECYCLE)


class TestSharedViewCamera:
    """The baked camera belongs to a FREEZE, not to a mark. Releasing it with
    any one mark leaves its siblings pointing at a deleted camera — and
    render_viewport(view="mark") then silently renders the scene camera and
    reports it as the frame the user drew on."""

    class _Item:
        def __init__(self, view_name):
            self.view_name = view_name
            self.mark_json = "{}"

    def _shared(self, item, collection):
        from mixar.modules.scribble_mark.core.marks import _view_shared
        return _view_shared(item, collection)

    def test_a_camera_used_by_a_sibling_is_kept(self):
        a, b = self._Item("cam1"), self._Item("cam1")
        assert self._shared(a, [a, b]) is True

    def test_the_last_mark_of_a_freeze_releases_its_camera(self):
        a = self._Item("cam1")
        assert self._shared(a, [a]) is False

    def test_a_different_freeze_does_not_keep_it_alive(self):
        a, b = self._Item("cam1"), self._Item("cam2")
        assert self._shared(a, [a, b]) is False

    def test_no_collection_means_do_not_guess(self):
        assert self._shared(self._Item("cam1"), None) is False
