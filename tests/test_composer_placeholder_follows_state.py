# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""A field that is being edited must still show the hint its latest layout set
(Mixar-AI/mixar-texture-painting#2070).

Blender keeps the button of a field under edit across redraws
(`but_update_from_old_block`) and refreshes it from the rebuilt button in
`but_update_old_active_from_new`. Upstream leaves the placeholder out of that
refresh because its placeholders never change. The island composer's does: it
reads "Mixie is working. Type here to steer it..." while a turn or run is
live and "Describe your scene here..." otherwise, and the composer is focused
whenever the island opens. A composer reopened mid-turn therefore kept the
steer hint after the turn ended. The live replay is harness case UI-26
(`scenarios/island_composer_placeholder_e2e.py`)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTERFACE = ROOT / "src/source/blender/editors/interface"
BUBBLE = ROOT / "src/source/blender/editors/space_agent_bubble"


def _strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def _function(text: str, signature: str) -> str:
    start = text.index(signature)
    return _strip_comments(text[start : text.index("\n}\n", start)])


def test_an_edited_field_takes_the_rebuilt_buttons_placeholder():
    text = (INTERFACE / "interface.cc").read_text(encoding="utf-8")
    refresh = _function(text, "static void but_update_old_active_from_new(Button *oldbut, Button *but)")
    # A swap, not a copy: each button frees its own placeholder string.
    assert "std::swap(oldbut->placeholder, but->placeholder);" in refresh
    # The kept button is the one that draws, so it is the one refreshed.
    keep = _function(text, "static bool but_update_from_old_block(")
    assert "oldbut_uptr->swap(*but_uptr);" in keep
    assert "but_update_old_active_from_new(oldbut, but);" in keep


def test_both_composer_layouts_set_the_hint_from_the_island_state_on_every_draw():
    text = _strip_comments((BUBBLE / "space_agent_bubble.cc").read_text(encoding="utf-8"))
    # The transcript strip (TOOLS) and the empty chat's whole-panel field (WINDOW).
    assert "ui::button_placeholder_set(input_but, state->placeholder);" in text
    assert "ui::button_placeholder_set(input_but, empty_probe.placeholder);" in text


def test_the_steer_hint_is_shown_only_while_work_is_live():
    text = (BUBBLE / "agent_ui_state.cc").read_text(encoding="utf-8")
    assert 'r_state->placeholder = IFACE_("Describe your scene here...");' in text
    code = _strip_comments(text)
    steerable = code[code.index("const bool steerable =") :]
    steerable = steerable[: steerable.index("PropertyRNA *messages")]
    assert 'enum_is(&scene_ptr, "mixie_chat_state", "BUSY")' in steerable
    assert "r_state->status_active" in steerable
    guard, _, hint = steerable.partition("if (steerable) {")
    assert 'r_state->placeholder = IFACE_("Mixie is working. Type here to steer it...");' in hint


def test_the_qa_dump_exports_a_fields_placeholder():
    text = _strip_comments((INTERFACE / "interface_qa_inspect.cc").read_text(encoding="utf-8"))
    export = text[text.index('json_str(out, "text", secret ? std::string() : text);') :]
    export = export[: export.index('json_str(out, "tip"')]
    assert "if (but->placeholder != nullptr) {" in export
    assert 'json_str(out, "placeholder", but->placeholder);' in export
