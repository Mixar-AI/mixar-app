# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the MIXAR-2182 render-write out-of-memory guards (mixar-backend#2182).

After a tiled Cycles render, the full frame is read back from disk and then
written to Blender's render result through `BlenderOutputDriver::write_render_tile`,
which copies it into a full-frame scratch `vector<float>`. Under memory pressure
that allocation threw `std::bad_alloc` on the render thread with nothing to catch
it, and the app terminated (`0xE06D7363`). The same write ends an untiled render.

- `src/intern/cycles/integrator/path_trace.cpp`: `PathTrace::tile_buffer_write`
  catches `std::bad_alloc` and reports "Out of memory writing the render result"
  as a render error (progress error + cancel), which the session and the Blender
  engine already stop on.
- `src/intern/cycles/blender/output_driver.cpp`: the scratch buffer is allocated
  before `RE_engine_begin_result`, so a failed allocation never leaves a render
  result begun and not ended.

Delete the hunks once upstream handles allocation failures in the result write."""

import difflib
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited"
FILES = {
    "intern/cycles/integrator/path_trace.cpp": {"  output_driver_->write_render_tile(tile);"},
    "intern/cycles/blender/output_driver.cpp": {
        "  vector<float> pixels(static_cast<size_t>(tile.size.x) * tile.size.y * 4);",
        "",
    },
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _upstream(rel: str) -> Path | None:
    configured = Path(os.environ.get("MIXAR_UPSTREAM_DIR") or ROOT / "upstream")
    for base in (configured, ROOT / "upstream", ROOT.parents[1] / "upstream", ROOT.parent / "mixar-texture-painting" / "upstream"):
        if (base / rel).exists():
            return base / rel
    return None


def _function(text: str, name: str) -> str:
    match = re.search(rf"^[A-Za-z][^\n;]*\b{re.escape(name)}\([^;{{]*?\)\n\{{\n", text, re.M)
    assert match, f"definition of {name} not found"
    return text[match.start():text.index("\n}\n", match.start()) + 3]


def test_result_write_reports_out_of_memory_instead_of_terminating():
    text = _read(ROOT / "src" / "intern/cycles/integrator/path_trace.cpp")
    body = _function(text, "PathTrace::tile_buffer_write")
    assert "try {\n    output_driver_->write_render_tile(tile);\n  }" in body
    assert "catch (const std::bad_alloc &) {" in body
    assert "Out of memory writing the render result" in body
    helper = _function(text, "report_out_of_memory")
    assert "progress->set_error(message);" in helper and "progress->set_cancel(message);" in helper
    assert "device->set_error(message);" in helper


def test_scratch_buffer_is_allocated_before_the_result_is_begun():
    body = _function(_read(ROOT / "src" / "intern/cycles/blender/output_driver.cpp"),
                     "BlenderOutputDriver::write_render_tile")
    alloc = body.index("vector<float> pixels(")
    assert body.count("vector<float> pixels(") == 1
    assert alloc < body.index("RE_engine_begin_result(")


@pytest.mark.parametrize("rel", sorted(FILES))
def test_overlay_differs_from_upstream_only_inside_marked_hunks(rel):
    upstream = _upstream(rel)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    ov = _read(ROOT / "src" / rel).split("\n")
    assert MIXAR_SPDX in ov
    markers = {"MIXAR-2182"}
    if rel.endswith("/path_trace.cpp"):
        markers.add("MIXAR-CPU-PRIORITY")
    ov = [l for l in ov if l != MIXAR_SPDX]
    fenced, active = set(), None
    for i, line in enumerate(ov):
        for marker in markers:
            if f"/* {marker} begin */" in line:
                assert active is None
                active = marker
        if active:
            fenced.add(i)
        for marker in markers:
            if f"/* {marker} end */" in line:
                assert active == marker
                active = None
    assert active is None
    up = _read(upstream).split("\n")
    allowed_removed = FILES[rel]
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, up, ov, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        # Blank separator lines around a fence are not code changes.
        assert all(j in fenced or not ov[j].strip() for j in range(j1, j2)), (
            f"{rel}: lines {j1 + 1}-{j2} differ from upstream outside a marked overlay")
        removed = set(up[i1:i2])
        assert removed <= allowed_removed, (
            f"{rel}: upstream lines removed outside the expected set: {sorted(removed - allowed_removed)}; "
            "re-copy the upstream file and re-apply the marked hunks")
