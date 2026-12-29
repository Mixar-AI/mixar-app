# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins `uvedit_ops.cc`: upstream's file plus one hunk in `uvedit_uv_straighten_elements`.

Upstream searches the two ends of the line with distances to points that were never set. On Windows they held leftover
memory that is not a number, so no end was found and Straighten moved nothing. Drop the overlay once upstream sets
them. Replayed in the app by UV-20 of the QA harness."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FILE = "source/blender/editors/uvedit/uvedit_ops.cc"
OVERLAY = ROOT / "src" / FILE
# A linked worktree has no submodule checkout of its own.
UPSTREAM = [ROOT / "upstream" / FILE, ROOT.parents[1] / "upstream" / FILE,
            ROOT.parents[1] / "mixar-texture-painting/upstream" / FILE]
SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
OURS = """  /* Mixar: `uvedit_line_update_endpoint` measures distances to both points before either is set. */
  float uv_start[2] = {0.0f, 0.0f};
  float uv_end[2] = {0.0f, 0.0f};
"""
THEIRS = """  float uv_start[2];
  float uv_end[2];
"""


def test_the_fix_is_there_once():
    assert OVERLAY.read_text(encoding="utf-8").count(OURS) == 1


def test_the_rest_is_upstreams_file():
    upstream = next((p for p in UPSTREAM if p.is_file()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    text = OVERLAY.read_text(encoding="utf-8")
    assert text.replace(SPDX, "", 1).replace(OURS, THEIRS, 1) == upstream.read_text(encoding="utf-8")
