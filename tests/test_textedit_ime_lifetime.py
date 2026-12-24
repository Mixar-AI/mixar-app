# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""A composition event queued before a field switch can outlive its payload."""

from pathlib import Path


def test_late_composition_is_consumed_before_editing_new_selection():
    source = (Path(__file__).resolve().parents[1] /
              "src/source/blender/editors/interface/interface_handlers.cc").read_text()
    handler = source.split("static int do_but_textedit(", 1)[1].split("\n}", 1)[0]
    before_input = handler.split("text_dictation_event(", 1)[0]
    guard = before_input.split("if (!ime_data &&", 1)[-1]
    assert guard != before_input
    for phase in ("START", "EVENT", "END"):
        assert "WM_IME_COMPOSITE_" + phase in guard.split("{", 1)[0]
    assert "return WM_UI_HANDLER_BREAK;" in guard.split("}", 1)[0]
