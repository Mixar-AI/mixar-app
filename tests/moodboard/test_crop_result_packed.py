# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Canvas crops preserve the source pixels and survive a save and reload.

``mixie.moodboard_crop_image`` (C++) writes the crop into a new GENERATED
image with no file behind it. Unpacked, it reloads as a blank image
while the board still shows its card. The native operator packs Channel Packed
crops. ``mixie.moodboard_apply_crop`` packs any remaining GENERATED images.

``bpy.types.Operator`` is a ``MagicMock`` here, so the Python operator is checked at
source level.
"""

import ast
import shutil
import subprocess
from pathlib import Path

import pytest

_CROP_OPS = Path(__file__).resolve().parents[2] / (
    "src/scripts/mixar/modules/moodboard/ui/operators/moodboard_crop_ops.py")
_NATIVE_CROP = Path(__file__).resolve().parents[2] / (
    "src/source/blender/editors/space_mixie/mixie_moodboard_ops_crop.cc")


@pytest.fixture(scope="module")
def passing_crops(tmp_path_factory):
    """Run the native crop and display blocks with Blender I/O stubbed for a one-pixel crop."""
    compiler = shutil.which("c++")
    if not compiler:
        pytest.skip("C++ compiler unavailable")
    source = _NATIVE_CROP.read_text(encoding="utf-8")
    start = source.index("\n", source.index("BLI_snprintf("))
    crop = source[start:source.index("  /* Read original item properties", start)]
    cache = _NATIVE_CROP.with_name("mixie_draw_moodboard_texture_cache.cc").read_text(encoding="utf-8")
    start = cache.index("  /* A >8-bit movie frame")
    display = cache[start:cache.index("  /* Same dimensions:", start)]
    code = r"""
#include <cstdio>
#include <cstring>
using uchar = unsigned char;
enum Space { SRGB, LINEAR, DATA };
enum Alpha { IMA_ALPHA_STRAIGHT, IMA_ALPHA_PREMUL, IMA_ALPHA_CHANNEL_PACKED, IMA_ALPHA_IGNORE };
struct Image { struct { Space name; } colorspace_settings; Alpha alpha_mode = IMA_ALPHA_STRAIGHT; };
struct ImBuf {
  Space space;
  struct { float *data; } float_buffer;
  struct { uchar *data; } byte_buffer;
  float *float_data() { return float_buffer.data; }
  uchar *byte_data() { return byte_buffer.data; }
  float *float_data_for_write() { return float_data(); }
  uchar *byte_data_for_write() { return byte_data(); }
  int flags = 0;
};
enum ImBufFlags { Zero = 0, ByteData = 1, AlphaChannelPacked = 1 << 14 };
bool flag_is_set(int flags, ImBufFlags flag) { return flags & flag; }
void IMB_mark_dirty(ImBuf *) {}
bool IMB_colormanagement_space_name_is_data(Space s) { return s == DATA; }
void IMB_colormanagement_copy_settings(ImBuf *src, ImBuf *dst) { dst->space = src->space; }
struct Point { int x, y; };
void IMB_copy_rect(ImBuf *dst, ImBuf *src, Point from, Point to, Point size) {
  if (from.x != 1 || from.y || to.x || to.y || size.x != 1 || size.y != 1) return;
  if (dst->byte_data() && src->byte_data())
    memcpy(dst->byte_data(), src->byte_data() + 4 * from.x, 4);
  if (dst->float_data() && src->float_data())
    memcpy(dst->float_data(), src->float_data() + 4 * from.x, 4 * sizeof(float));
}
void BKE_image_release_ibuf(Image *, ImBuf *, void *) {}
#define BKE_report(...) ((void)0)

enum Stage { DISPLAY, LIVE, SAVE_FLIP };
bool check(bool floats, Space file, Space pixels, Alpha alpha, Alpha expected, Stage stage = DISPLAY) {
  uchar bytes[8] = {0, 0, 0, 0, 64, 119, 211, 128}, out_b[4] = {};
  if (alpha == IMA_ALPHA_IGNORE) bytes[7] = 0;  // Inverted after loading.
  float values[8] = {0, 0, 0, 0, 0.5f, 0.216f, 1.25f, 0.5f}, out_f[4] = {};
  Image src{{file}, alpha}, dst{}, *src_image = &src;
  ImBuf in{pixels, {floats ? values : nullptr}, {floats ? nullptr : bytes}}, out{};
  ImBuf *src_ibuf = &in;
  const int px1 = 1, py1 = 0, src_width = 2, crop_width = 1, crop_height = 1;
  const int bmain = 0, crop_name = 0, IMA_GENTYPE_BLANK = 0, OPERATOR_CANCELLED = 0;
  void *lock = nullptr;
  auto BKE_image_add_generated = [&](int, int, int, int, int, bool use_float, auto...) {
    dst.colorspace_settings.name = out.space = use_float ? LINEAR : SRGB;
    if (use_float) out.float_buffer.data = out_f;
    else out.byte_buffer.data = out_b;
    return &dst;
  };
  auto BKE_image_acquire_ibuf = [&](Image *, void *, void **l) { *l = nullptr; return &out; };
  bool generated = true;
  auto BKE_image_packfile_ensure = [&](int, Image *image, void *, const char *, int) {
    if (image != &dst) return;
    generated = false;
    out.flags = ImBufFlags::ByteData;  // writeimage.cc replaces the flags.
  };
""" + crop + r"""
  Image *image = &dst;
  ImBuf *ibuf = &out;
  if (generated) BKE_image_packfile_ensure(bmain, image, nullptr, nullptr, 0);  // Python fallback.
  if (stage == LIVE) {  // Image Editor reads the buffer before the board draws.
    return dst.alpha_mode == expected && flag_is_set(out.flags, ImBufFlags::AlphaChannelPacked);
  }
  float green = 0;
  auto IMB_byte_from_float = [&](ImBuf *buf) {
    buf->byte_buffer.data = out_b;
    green = buf->float_data()[1];
    if (!(buf->flags & ImBufFlags::AlphaChannelPacked)) green /= buf->float_data()[3];
  };
  auto display = [&]() {
""" + display + r"""
  };
  display();
  if (stage == SAVE_FLIP) {
    BKE_image_packfile_ensure(bmain, image, nullptr, nullptr, 0);
    IMB_byte_from_float(ibuf);  // Flip refreshes the existing bytes.
    display();
  }
  // readimage.cc makes ignored alpha opaque and premultiplies straight colour floats.
  if (dst.alpha_mode == IMA_ALPHA_IGNORE) out_b[3] = 255;
  if (floats && pixels != DATA && dst.alpha_mode == IMA_ALPHA_STRAIGHT)
    for (int c = 0; c < 3; c++) out_f[c] *= out_f[3];
  const float expected_green = expected == IMA_ALPHA_CHANNEL_PACKED ? values[5] : values[5] / values[7];
  return out.space == pixels && dst.colorspace_settings.name == pixels &&
         dst.alpha_mode == expected && (!floats || green == expected_green) &&
         (floats ? !memcmp(out_f, values + 4, sizeof(out_f)) : !memcmp(out_b, bytes + 4, 4));
}
int main() {
  if (check(false, SRGB, SRGB, IMA_ALPHA_PREMUL, IMA_ALPHA_STRAIGHT)) puts("bytes");
  if (check(false, SRGB, SRGB, IMA_ALPHA_IGNORE, IMA_ALPHA_STRAIGHT)) puts("edited_alpha");
  if (check(false, DATA, DATA, IMA_ALPHA_CHANNEL_PACKED, IMA_ALPHA_CHANNEL_PACKED)) puts("data_bytes");
  if (check(false, DATA, DATA, IMA_ALPHA_STRAIGHT, IMA_ALPHA_CHANNEL_PACKED, LIVE)) puts("live_data");
  if (check(true, DATA, DATA, IMA_ALPHA_STRAIGHT, IMA_ALPHA_CHANNEL_PACKED)) puts("data_float");
  if (check(true, SRGB, LINEAR, IMA_ALPHA_CHANNEL_PACKED, IMA_ALPHA_CHANNEL_PACKED)) puts("packed");
  if (check(true, SRGB, LINEAR, IMA_ALPHA_CHANNEL_PACKED, IMA_ALPHA_CHANNEL_PACKED, SAVE_FLIP))
    puts("save_flip");
  if (check(true, SRGB, LINEAR, IMA_ALPHA_STRAIGHT, IMA_ALPHA_PREMUL)) puts("translucent");
}
"""
    binary = tmp_path_factory.mktemp("crop") / "crop"
    subprocess.run([compiler, "-std=c++17", "-x", "c++", "-", "-o", binary],
                   input=code, text=True, check=True)
    return subprocess.check_output([binary], text=True).splitlines()


@pytest.mark.parametrize("case", [
    "bytes", "edited_alpha", "data_bytes", "live_data", "data_float", "packed", "save_flip", "translucent",
])
def test_crop_preserves_rgba_on_display_and_reload(passing_crops, case):
    assert case in passing_crops


def _apply_crop_execute():
    tree = ast.parse(_CROP_OPS.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and \
                node.name == "MIXIE_OT_moodboard_apply_crop":
            for child in node.body:
                if isinstance(child, ast.FunctionDef) and \
                        child.name == "execute":
                    return child
    raise AssertionError("moodboard_crop_ops has no apply_crop execute")


def _calls(node, attr):
    return [
        child for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Attribute)
        and child.func.attr == attr
    ]


def test_apply_crop_packs_the_new_image():
    execute = _apply_crop_execute()
    crops = _calls(execute, "moodboard_crop_image")
    packs = _calls(execute, "pack")
    assert crops and packs
    assert packs[0].lineno > crops[0].lineno, "pack after the crop runs"


def test_only_images_the_crop_added_are_packed():
    """Snapshot before the crop, so nothing already on file is re-packed."""
    execute = _apply_crop_execute()
    source = ast.get_source_segment(
        _CROP_OPS.read_text(encoding="utf-8"), execute)
    snapshot = source.index("bpy.data.images.keys()")
    assert snapshot < source.index("moodboard_crop_image(")
    assert "image.name in before" in source
    assert "'GENERATED'" in source


def test_a_pack_failure_does_not_abort_the_crop():
    execute = _apply_crop_execute()
    guarded = [
        child for child in ast.walk(execute)
        if isinstance(child, ast.Try)
        and _calls(ast.Module(body=child.body, type_ignores=[]), "pack")
    ]
    assert guarded
    assert any(
        isinstance(handler.type, ast.Name)
        and handler.type.id == "RuntimeError"
        for handler in guarded[0].handlers
    )
