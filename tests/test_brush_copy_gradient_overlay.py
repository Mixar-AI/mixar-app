# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins `brush.cc`: upstream's file plus one hunk in `brush_copy_data`.

Upstream copies every curve of a brush but not its gradient, while `brush_free_data` frees it. A copied brush (Duplicate
Asset makes one) then shared the gradient with the original, which was left with freed memory. Drop the overlay once
upstream copies the gradient. Replayed in the app by PAINT-140 of the QA harness."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FILE = "source/blender/blenkernel/intern/brush.cc"
OVERLAY = ROOT / "src" / FILE
# A linked worktree has no submodule checkout of its own.
UPSTREAM = [ROOT / "upstream" / FILE, ROOT.parents[1] / "upstream" / FILE,
            ROOT.parents[1] / "mixar-texture-painting/upstream" / FILE]
SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
OURS = """
  /* Mixar: `brush_free_data` frees the gradient, so a copy needs one of its own. */
  if (brush_src->gradient != nullptr) {
    brush_dst->gradient = MEM_dupalloc(brush_src->gradient);
  }
"""
THEIRS = """"""


def test_the_fix_is_there_once():
    assert OVERLAY.read_text(encoding="utf-8").count(OURS) == 1


def test_the_rest_is_upstreams_file():
    upstream = next((p for p in UPSTREAM if p.is_file()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    text = OVERLAY.read_text(encoding="utf-8")
    assert text.replace(SPDX, "", 1).replace(OURS, THEIRS, 1) == upstream.read_text(encoding="utf-8")
