# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins `src/source/blender/draw/engines/eevee/eevee_lookdev.cc`, upstream's file plus
the hunks fenced by `/* MIXAR-2136 begin */ ... /* MIXAR-2136 end */` (mixar-backend#2136).

`ensure_2d_array` reports a creation attempt even when GPU texture creation failed, so
`LookdevModule::store_world_probe_data` passed a null world probe to
`GPU_texture_mipmap_mode` (the reported crash), and `rotate_world_probe_data` bound it.
Both now return when the texture is not valid. A QA hook (event simulation and
`debug_value == 2136`) drops the texture once to exercise the path.

Delete the overlay once upstream checks the texture after `ensure_2d_array`."""

import difflib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REL = "source/blender/draw/engines/eevee/eevee_lookdev.cc"
OVERLAY = ROOT / "src" / REL
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _function(text: str, name: str) -> str:
    match = re.search(rf"^[A-Za-z][^\n;]*\b{re.escape(name)}\(", text, re.M)
    assert match, f"definition of {name} not found"
    return text[match.start():text.index("\n}\n", match.start()) + 3]


def test_store_returns_before_using_a_null_world_probe():
    body = _function(_read(OVERLAY), "LookdevModule::store_world_probe_data")
    guard = body.index("if (!world_sphere_probe_.is_valid()) {\n      return;")
    assert guard < body.index("GPU_texture_mipmap_mode(world_sphere_probe_")
    assert guard < body.index("world_sphere_probe_.mip_view(0)")


def test_rotate_skips_a_missing_world_probe():
    body = _function(_read(OVERLAY), "LookdevModule::rotate_world_probe_data")
    assert body.index("if (!world_sphere_probe_.is_valid()) {") < body.index('bind_texture("in_sphere_tx"')


def test_overlay_differs_from_upstream_only_inside_marked_hunks():
    upstream = next((p for p in (ROOT / "upstream" / REL, ROOT.parents[1] / "upstream" / REL,
                                 ROOT.parent / "mixar-texture-painting" / "upstream" / REL) if p.exists()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    ov = [l for l in _read(OVERLAY).split("\n") if l != MIXAR_SPDX]
    fenced, depth = set(), 0
    for i, line in enumerate(ov):
        if "/* MIXAR-2136 begin */" in line:
            depth += 1
        if depth:
            fenced.add(i)
        if "/* MIXAR-2136 end */" in line:
            depth -= 1
    up = _read(upstream).split("\n")
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, up, ov, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        assert not set(up[i1:i2]) - {""}, "an upstream line was changed outside a MIXAR-2136 fence"
        assert all(j in fenced or not ov[j].strip() for j in range(j1, j2)), (
            f"lines {j1 + 1}-{j2} differ from upstream outside a MIXAR-2136 fence")
