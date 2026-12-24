# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""An attachment read as emulated sub-pass input must survive the next bind.

On an OpenGL context with neither `GL_EXT_shader_framebuffer_fetch` nor
`GL_ARB_texture_barrier`, `GLFrameBuffer::subpass_transition_impl` unhooks a
color attachment from the frame-buffer while a shader reads it. Upstream moved
the attachment out of `attachments_` into `tmp_detached_` for that, and
`GLFrameBuffer::bind()` then cleared `tmp_detached_`: the frame-buffer lost the
texture. EEVEE renders its refraction layer after its opaque layer on the same
g-buffer frame-buffer; the second layer's read transition found an empty slot
and called `detach_from()` on a null texture (crash reports from Windows,
Intel, in the viewport, after a material got Raytraced Transmission).

The overlay keeps the attachment in `attachments_`. `tmp_detached_` only marks
the slot as unhooked, `update_attachments()` leaves marked slots out of the GL
object, and `bind()` hooks them back.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "src/source/blender/gpu/opengl/gl_framebuffer.cc"
# A linked worktree has no submodule checkout of its own; read the main checkout's.
UPSTREAM_CANDIDATES = (
    ROOT / "upstream/source/blender/gpu/opengl/gl_framebuffer.cc",
    ROOT.parents[1] / "upstream/source/blender/gpu/opengl/gl_framebuffer.cc",
    ROOT.parents[1] / "mixar-texture-painting/upstream/source/blender/gpu/opengl/gl_framebuffer.cc",
)

# The upstream lines the overlay replaces. Everything else is kept as it is.
REPLACED = {
    "gl_attachments_[type - GPU_FB_COLOR_ATTACHMENT0] = (attach.tex) ? gl_attachment : GL_NONE;",
    "first_attachment = (attach.tex) ? type : first_attachment;",
    "if (attach.tex == nullptr) {",
    "this->attachment_set(type, tmp_detached_[type]);",
    "tmp_detached_[type].tex->detach_from(this);",
    # Kept, one level deeper: only when the slot is not marked yet.
    "tmp_detached_[type] = this->attachments_[type];",
    "GPU_texture_bind_ex(tmp_detached_[type].tex, GPUSamplerState::default_sampler(), i);",
    "if (!GLContext::texture_barrier_support && !GLContext::framebuffer_fetch_support) {",
    "tmp_detached_[index] = GPU_ATTACHMENT_NONE;",
}


def _code(text: str) -> str:
    """The text without comments, so prose never satisfies an assertion."""
    return re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))


def _fn(signature: str) -> str:
    text = OVERLAY.read_text(encoding="utf-8")
    start = text.index(signature)
    return _code(text[start : text.index("\n}\n", start)])


def _emulation_branch() -> str:
    """The last `else` of the transition: no frame-buffer fetch and no texture barrier."""
    body = _fn("void GLFrameBuffer::subpass_transition_impl(")
    barrier = body.index("else if (GLContext::texture_barrier_support) {")
    return body[body.index("\n  else {\n", barrier) :]


def test_a_read_attachment_stays_in_the_frame_buffer():
    branch = _emulation_branch()
    # Nothing takes the texture out of `attachments_` or puts one back from `tmp_detached_`.
    for call in ("detach_from(", "attachment_set(", "attachment_remove("):
        assert call not in branch, call
    # The mark is set once: a second read of the same slot must not overwrite it with nothing.
    assert (
        "        if (tmp_detached_[type].tex == nullptr) {\n"
        "          tmp_detached_[type] = this->attachments_[type];\n"
        "          dirty_attachments_ = true;\n"
        "        }\n"
        "        GPU_texture_bind_ex(this->attachments_[type].tex, "
        "GPUSamplerState::default_sampler(), i);\n"
    ) in branch
    # Writing again only removes the mark and asks for the GL object to be updated.
    assert (
        "        if (tmp_detached_[type].tex != nullptr) {\n"
        "          \n"
        "          tmp_detached_[type] = GPU_ATTACHMENT_NONE;\n"
        "          dirty_attachments_ = true;\n"
        "        }\n"
    ) in branch
    assert branch.rstrip().endswith("if (dirty_attachments_) {\n      this->update_attachments();\n    }\n  }")


def test_the_mark_is_never_used_as_a_texture():
    """Nothing tells `tmp_detached_` when its texture is freed: only compare it with null."""
    code = _code(OVERLAY.read_text(encoding="utf-8"))
    uses = re.findall(r"tmp_detached_\[\w+\]\.tex\b[^\n;,)]*", code)
    assert uses and all(re.fullmatch(r"tmp_detached_\[\w+\]\.tex [!=]= nullptr", use.strip()) for use in uses), uses
    assert "tmp_detached_[type])" not in code and "tmp_detached_[index])" not in code


def test_update_attachments_leaves_marked_slots_out_of_the_gl_object():
    body = _fn("void GLFrameBuffer::update_attachments()")
    assert (
        "const bool read_unhooked = subpass_input_unhooks_attachment() &&\n"
        "                               tmp_detached_[type].tex != nullptr;\n"
        "    const bool is_hooked = (attach.tex != nullptr) && !read_unhooked;"
    ) in body
    assert "if (!is_hooked) {\n      glFramebufferTexture(GL_FRAMEBUFFER, gl_attachment, 0, 0);\n      continue;\n    }" in body
    assert "(is_hooked) ? gl_attachment : GL_NONE;" in body
    # With a texture barrier the mark only silences the feedback-loop check: nothing is unhooked.
    helper = _fn("static bool subpass_input_unhooks_attachment()")
    assert "return !GLContext::texture_barrier_support && !GLContext::framebuffer_fetch_support;" in helper


def test_bind_hooks_read_attachments_back_instead_of_dropping_them():
    body = _fn("void GLFrameBuffer::bind(bool enabled_srgb)")
    start = body.index("if (subpass_input_unhooks_attachment()) {")
    update = body.index("if (dirty_attachments_) {", start)
    block = body[start:update]
    assert (
        "      if (tmp_detached_[index].tex != nullptr) {\n"
        "        tmp_detached_[index] = GPU_ATTACHMENT_NONE;\n"
        "        dirty_attachments_ = true;\n"
        "      }\n"
    ) in block
    assert block.count("GPU_ATTACHMENT_NONE") == 1
    # The clear load action comes after the bind, so it reaches the attachment again.
    clear = _fn("void GLFrameBuffer::attachment_set_loadstore_op(")
    assert "attachment_set(" not in clear


def test_the_marks_start_empty():
    """The header declares the array without a value, and `bind()` now reads it."""
    text = _code(OVERLAY.read_text(encoding="utf-8"))
    init = "  for (GPUAttachment &detached : tmp_detached_) {\n    detached = GPU_ATTACHMENT_NONE;\n  }\n"
    first = text.index("GLFrameBuffer::GLFrameBuffer(const char *name) : FrameBuffer(name)\n{")
    second = text.index("GLFrameBuffer::GLFrameBuffer(\n", first)
    end = text.index("GLFrameBuffer::~GLFrameBuffer()", second)
    assert init in text[first:second] and init in text[second:end]


def test_upstream_lines_survive_in_order_and_the_hunks_are_marked():
    upstream = next((p for p in UPSTREAM_CANDIDATES if p.exists()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    up = upstream.read_text(encoding="utf-8").splitlines()
    ov = OVERLAY.read_text(encoding="utf-8").splitlines()
    # Every replaced line is still upstream's: a pin bump that rewrites them needs a new look.
    assert REPLACED <= {line.strip() for line in up}
    kept = [line for line in up if line.strip() not in REPLACED]
    it = iter(ov)
    assert all(any(line == other for other in it) for line in kept)
    assert len(re.findall(r"MIXAR-2311", "\n".join(ov))) >= 5
