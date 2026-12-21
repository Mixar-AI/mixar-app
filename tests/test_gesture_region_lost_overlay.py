# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Gesture modals cancel once their region is gone (mixar-backend#2143)."""

import re
from pathlib import Path
from unittest import SkipTest

ROOT = Path(__file__).resolve().parents[1]
PATH = Path("source/blender/windowmanager/intern/wm_gesture_ops.cc")
SOURCE = (ROOT / "src" / PATH).read_text(encoding="utf-8")
MODALS = (
    "WM_gesture_box_modal",
    "WM_gesture_circle_modal",
    "WM_gesture_lasso_modal",
    "WM_gesture_polyline_modal",
    "WM_gesture_straightline_modal",
    "WM_gesture_straightline_oneshot_modal",
)
GUARD = re.compile(
    r"\{\n  /\* MIXAR-2143 begin \*/\n  if \(gesture_region_lost\(C, op\)\) \{\n"
    r"    return OPERATOR_CANCELLED;\n  \}\n  /\* MIXAR-2143 end \*/\n"
)


def test_every_gesture_modal_cancels_first_when_its_region_is_gone():
    for name in MODALS:
        body = SOURCE.split(f"wmOperatorStatus {name}(", 1)[1]
        assert GUARD.match(body[body.index("{"):]), name


def test_lost_region_ends_the_gesture():
    body = SOURCE.split("static bool gesture_region_lost(bContext *C, wmOperator *op)\n{", 1)[1]
    body = body.split("\n}", 1)[0]
    assert "if (CTX_wm_region(C) != nullptr) {\n    return false;" in body
    assert "gesture_modal_end(C, op);" in body


def test_overlay_is_upstream_plus_the_guard():
    candidates = (base / "upstream" / PATH for base in (ROOT, ROOT.parents[1]))
    upstream = next((path for path in candidates if path.is_file()), None)
    if upstream is None:
        raise SkipTest("No Blender checkout")
    stripped = SOURCE.replace(" * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n", "")
    stripped = re.sub(r"\n/\* MIXAR-2143 begin \*/.*?/\* MIXAR-2143 end \*/\n", "", stripped, flags=re.S)
    stripped = re.sub(r"  /\* MIXAR-2143 begin \*/.*?/\* MIXAR-2143 end \*/\n", "", stripped, flags=re.S)
    assert stripped == upstream.read_text(encoding="utf-8")
