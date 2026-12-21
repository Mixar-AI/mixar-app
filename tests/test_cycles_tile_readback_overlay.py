# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the actual disk readback body with a failing RenderBuffers allocation."""

import shutil
import subprocess
from pathlib import Path
from unittest import SkipTest

ROOT = Path(__file__).resolve().parents[1]
TILE = Path("intern/cycles/session/tile.cpp")
READ = "bool TileManager::read_full_buffer_from_disk("


def test_overlay_is_local_to_readback():
    upstream = ROOT / "upstream" / TILE
    if not upstream.exists():
        raise SkipTest("No Blender checkout")
    original = upstream.read_text(encoding="utf-8")
    overlay = (ROOT / "src" / TILE).read_text(encoding="utf-8")
    for header in ("climits", "cstdint", "new"):
        overlay = overlay.replace(f"#include <{header}>\n", "")
    start = overlay.index("  /* MIXAR-2182:")
    end = overlay.index("  if (!node_from_image_spec", start)
    assert overlay[:start] + "  buffers->reset(buffer_params);\n\n" + overlay[end:] == original


def test_readback_rejects_bad_sizes_and_recovers_after_bad_alloc(tmp_path):
    compiler = shutil.which("c++")
    if not compiler:
        raise SkipTest("Needs a C++ compiler")
    text = (ROOT / "src" / TILE).read_text(encoding="utf-8")
    start = text.index(READ)
    body = text[start:text.index("\n}", start) + 2]
    source = tmp_path / "readback.cpp"
    source.write_text(STUBS + body + CASES, encoding="utf-8")
    exe = tmp_path / "readback.exe"
    subprocess.run([compiler, "-std=c++17", "-o", exe, source], check=True)
    subprocess.run([exe], check=True)


STUBS = r"""
#include <cassert>
#include <climits>
#include <cstdint>
#include <iostream>
#include <memory>
#include <new>
#include <string_view>
using namespace std;
#define LOG_ERROR cerr
struct ImageSpec { int width, height, nchannels, depth = 1; } spec_data;
struct BufferParams { int width, height, pass_stride; } metadata;
struct DenoiseParams {};
enum { ATTR_DENOISE_SOCKET_PREFIX };
enum class TypeDesc { FLOAT };
int resets = 0, reads = 0;
bool fail = false;
struct RenderBuffers {
  struct { float *data() { return nullptr; } } buffer;
  void reset(const BufferParams &) {
    ++resets;
    if (fail) throw bad_alloc();
  }
};
struct ImageInput {
  static ImageInput *open(string_view) { return new ImageInput; }
  const ImageSpec &spec() { return spec_data; }
  bool read_image(int, int, int, int, TypeDesc, float *) { ++reads; return true; }
  bool close() { return true; }
  const char *geterror() { return ""; }
};
bool buffer_params_from_image_spec_atttributes(BufferParams *p, const ImageSpec &) {
  *p = metadata;
  return true;
}
bool node_from_image_spec_atttributes(DenoiseParams *, const ImageSpec &, int) { return true; }
struct TileManager {
  bool read_full_buffer_from_disk(string_view, RenderBuffers *, DenoiseParams *);
};
"""

CASES = r"""
int main() {
  TileManager manager;
  RenderBuffers buffers;
  DenoiseParams denoise;
  auto read = [&](BufferParams params) {
    metadata = params;
    return manager.read_full_buffer_from_disk("test", &buffers, &denoise);
  };
  spec_data = {256, 128, 8};
  assert(!read({256, -1, 8}));
  assert(!read({255, 128, 8}));
  assert(!read({256, 128, 4}));
  spec_data = {256, 128, 0};
  assert(!read({256, 128, 0}));
  spec_data = {0, 128, 8};
  assert(!read({0, 128, 8}));
  spec_data = {256, 0, 8};
  assert(!read({256, 0, 8}));
  spec_data = {INT_MAX, 1, 2};
  assert(!read({INT_MAX, 1, 2}));
  spec_data = {INT_MAX, INT_MAX, 1};
  assert(!read({INT_MAX, INT_MAX, 1}));
  assert(resets == 0 && reads == 0);
  spec_data = {256, 128, 8};
  fail = true;
  assert(!read({256, 128, 8}));
  assert(resets == 1 && reads == 0);
  fail = false;
  assert(read({256, 128, 8}));
  assert(resets == 2 && reads == 1);
}
"""
