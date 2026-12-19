# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the handling of a viewport texture that fails to allocate (mixar-backend#2231).

`gpu_viewport_textures_create` (`src/source/blender/gpu/intern/gpu_viewport.cc`) creates the
region viewport's colour, overlay and depth textures and clears each one. When a texture cannot
be allocated (on Vulkan, VMA out of device memory) `GPU_texture_create_2d` returns nullptr and
`GPU_texture_clear` dereferenced it: Windows/NVIDIA/Vulkan crashes in
`GPU_texture_clear <- gpu_viewport_textures_create <- GPU_viewport_bind` on 4.5.5. Upstream's
own fallback at the end of that function, `GPU_viewport_free`, would free the viewport the
caller still holds.

The overlay is upstream's file plus `MIXAR-2231` fenced hunks: a null texture discards every
viewport texture (detaching, never freeing, an off-screen's shared depth texture) and zeroes the
size so the next bind retries. `wm_draw.cc` then sees a null colour texture after
`GPU_viewport_bind`, unbinds, frees the region's draw buffer (releasing its draw-manager GPU
memory) and skips drawing that region; the next redraw retries."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VIEWPORT = ROOT / "src/source/blender/gpu/intern/gpu_viewport.cc"
WM_DRAW = ROOT / "src/source/blender/windowmanager/intern/wm_draw.cc"
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2231 begin \*/\n.*?[ \t]*/\* MIXAR-2231 end \*/\n\n?", re.S)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _body(text: str, signature: str) -> str:
    start = text.index(signature)
    return text[start : text.index("\n}\n", start)]


def _upstream_viewport():
    # A linked worktree (`<checkout>/.worktrees/<name>`) has no submodule checkout of its own;
    # read the main checkout's, as `settings.sh` does.
    for base in (ROOT, ROOT.parents[1]):
        path = base / "upstream/source/blender/gpu/intern/gpu_viewport.cc"
        if path.exists():
            return path
    return None


def test_every_viewport_texture_is_null_checked_before_it_is_cleared():
    body = _body(_read(VIEWPORT), "static void gpu_viewport_textures_create(GPUViewport *viewport)\n{")
    clears = [m.start() for m in re.finditer(r"GPU_texture_clear\(", body)]
    assert len(clears) == 5
    guards = {
        "viewport->color_render_tx[0], GPU_DATA_FLOAT":
            "if (!viewport->color_render_tx[0] || !viewport->color_overlay_tx[0]) {",
        "viewport->color_render_tx[1], GPU_DATA_FLOAT":
            "if (!viewport->color_render_tx[1] || !viewport->color_overlay_tx[1]) {",
        "viewport->depth_tx, GPU_DATA_FLOAT": "if (!viewport->depth_tx) {",
    }
    discard = "      gpu_viewport_textures_discard(viewport);\n      return;\n    }\n"
    for clear, guard in guards.items():
        use = body.index("GPU_texture_clear(" + clear)
        at = body.rindex(guard, 0, use)
        assert body.index(discard, at) < use
        # The guard follows the texture's creation.
        assert body.rindex("GPU_texture_create_2d(", 0, at) < at


def test_a_failed_texture_never_frees_the_viewport_or_a_shared_depth_texture():
    text = _read(VIEWPORT)
    body = _body(text, "static void gpu_viewport_textures_discard(GPUViewport *viewport)\n{")
    detach = body.index("viewport->depth_tx = nullptr;")
    free = body.index("gpu_viewport_textures_free(viewport);")
    assert detach < free
    assert "viewport->size = int2(0);" in body
    assert "GPU_viewport_free" not in body


def test_the_overlay_only_adds_the_marked_hunks_to_upstream():
    """Keep the overlay insert-only so an upstream bump is a re-copy."""
    upstream = _upstream_viewport()
    if upstream is None:
        pytest.skip("no upstream checkout")
    ov = _read(VIEWPORT)
    assert MIXAR_SPDX in ov
    assert len(MARKED.findall(ov)) == 4
    assert MARKED.sub("", ov.replace(MIXAR_SPDX, "", 1)) == _read(upstream)


def test_region_bind_drops_the_draw_buffer_when_the_viewport_has_no_textures():
    body = _body(_read(WM_DRAW), "static bool wm_draw_region_bind(ARegion *region, int view)\n{")
    bind = body.index("GPU_viewport_bind(region->runtime->draw_buffer->viewport, view")
    check = body.index("GPU_viewport_color_texture(region->runtime->draw_buffer->viewport, 0) == nullptr")
    unbind = body.index("GPU_viewport_unbind(region->runtime->draw_buffer->viewport);", check)
    free = body.index("wm_draw_region_buffer_free(region);", check)
    fail = body.index("return false;", check)
    assert bind < check < unbind < free < fail
    assert body.rstrip().endswith("return true;")


def test_no_region_is_drawn_after_a_failed_bind():
    text = _read(WM_DRAW)
    for call in re.finditer(r"wm_draw_region_bind\(&?region, (?:0|view)\)", text):
        line_start = text.rindex("\n", 0, call.start()) + 1
        line = text[line_start : text.index("\n", call.start())]
        nxt = text[call.end() : call.end() + 200]
        if "ED_region_do_draw" not in nxt and "GPU_clear_color" not in nxt:
            continue  # WM_draw_region_viewport_bind: its callers check the viewport themselves.
        if "GPU_clear_color" in nxt:
            continue  # Menus use an off-screen buffer, never a viewport.
        assert line.strip().startswith(("if (wm_draw_region_bind(", "if (!wm_draw_region_bind(")), line
    stereo = text.index("GPU_viewport_stereo_composite(viewport, win->stereo3d_format);")
    assert "if (use_viewport && region.runtime->draw_buffer) {" in text[stereo - 200 : stereo]
