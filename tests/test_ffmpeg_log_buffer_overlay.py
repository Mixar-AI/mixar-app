# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins `src/source/blender/imbuf/movie/intern/movie_util.cc`, upstream's file plus
the hunks fenced by `/* MIXAR-2099 begin */ ... /* MIXAR-2099 end */`
(mixar-backend#2099).

`ffmpeg_log_callback` used `BLI_vsnprintf`'s untruncated return value as an index.
An FFmpeg error message of 1024+ characters wrote past `ffmpeg_last_error_buffer`,
an empty one wrote before it (`n - 1` wraps to `SIZE_MAX`), and the accumulation
buffer's `buffer_used` could run past its 1 KB. The writes corrupted the
neighbouring statics, including the callback's own `static std::mutex`: on Windows
the app died with fail-fast 0xC0000409, matching the reported crash on unlock.
`ffmpeg_log_to_buffer` now returns the written length (`BLI_vsnprintf_rlen`), the
error strip only removes a real trailing newline, and the accumulation buffer
flushes when full.

Delete the overlay once upstream bounds these indices itself."""

import difflib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REL = "source/blender/imbuf/movie/intern/movie_util.cc"
OVERLAY = ROOT / "src" / REL
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited"
REPLACED = {
    "  n = BLI_vsnprintf(buffer, buffer_maxncpy, format, args_cpy);",
    "    ffmpeg_last_error_buffer[n - 1] = '\\0';",
    "    if (buffer_used >= sizeof(buffer) || (buffer_used > 0 && buffer[buffer_used - 1] == '\\n')) {",
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _function(text: str, name: str) -> str:
    match = re.search(rf"^[A-Za-z][^\n;]*\b{re.escape(name)}\([^;{{]*?\)\n\{{\n", text, re.M)
    assert match, f"definition of {name} not found"
    return text[match.start():text.index("\n}\n", match.start()) + 3]


def test_log_helper_returns_the_written_length():
    body = _function(_read(OVERLAY), "ffmpeg_log_to_buffer")
    assert "BLI_vsnprintf_rlen(buffer, buffer_maxncpy, format, args_cpy)" in body
    assert "BLI_vsnprintf(buffer" not in body


def test_callback_never_indexes_outside_its_buffers():
    body = _function(_read(OVERLAY), "ffmpeg_log_callback")
    # Empty message: no `n - 1` without `n > 0`; only a real newline is stripped.
    assert "if (n > 0 && ffmpeg_last_error_buffer[n - 1] == '\\n') {" in body
    assert "ffmpeg_last_error_buffer[n - 1] = '\\0';\n    }" in body
    # The accumulation buffer flushes at its written capacity.
    assert "buffer_used >= sizeof(buffer) - 1 ||" in body


def test_overlay_differs_from_upstream_only_inside_marked_hunks():
    upstream = next((p for p in (ROOT / "upstream" / REL, ROOT.parents[1] / "upstream" / REL,
                                 ROOT.parent / "mixar-texture-painting" / "upstream" / REL) if p.exists()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    ov = [l for l in _read(OVERLAY).split("\n") if l != MIXAR_SPDX]
    assert sum("MIXAR-2099 begin" in l for l in ov) == sum("MIXAR-2099 end" in l for l in ov) == 3
    fenced, depth = set(), 0
    for i, line in enumerate(ov):
        if "/* MIXAR-2099 begin */" in line:
            depth += 1
        if depth:
            fenced.add(i)
        if "/* MIXAR-2099 end */" in line:
            depth -= 1
    up = _read(upstream).split("\n")
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, up, ov, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        assert all(j in fenced or not ov[j].strip() for j in range(j1, j2)), (
            f"lines {j1 + 1}-{j2} differ from upstream outside a MIXAR-2099 fence")
        removed = set(up[i1:i2]) - {""}
        assert removed <= REPLACED, (
            f"upstream lines removed outside the expected set: {sorted(removed - REPLACED)}; "
            "re-copy upstream movie_util.cc and re-apply the MIXAR-2099 hunks")
