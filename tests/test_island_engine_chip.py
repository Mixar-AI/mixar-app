# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native engine chip paint contract for both composer widths."""

from pathlib import Path
import unittest


CPP = Path(__file__).resolve().parents[1] / "src/source/blender/editors/space_agent_bubble"


class EngineChipTest(unittest.TestCase):
    def test_state_tinted_gamepad_is_drawn_before_icon_only_return(self):
        source = (CPP / "agent_ui_engine.cc").read_text(encoding="utf-8")
        draw = source.split("void draw_chip(", 1)[1].split("\n}", 1)[0]
        shared, full = draw.split("if (layout.engine_icon_only)", 1)
        self.assertRegex(shared, r"agent_ui_icon_draw\(AGENT_ICON_GAMEPAD,.*dot_for\(state.engine_state\)")
        self.assertLess(full.index("return;"), full.index("state.engine_chip_name"))
        icons = (CPP / "agent_ui_icons.cc").read_text(encoding="utf-8")
        self.assertIn("case AGENT_ICON_GAMEPAD:", icons)
        artwork = (CPP / "agent_ui_tab_icons.cc").read_text(encoding="utf-8")
        self.assertIn("icon == AGENT_ICON_GAMEPAD", artwork)
