/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

static void clip_linux_window_corners(wmWindow *win)
{
  const auto *ghost = static_cast<GHOST_IWindow *>(win->runtime->ghostwin);
  if (!ghost || !ghost->supportsTransparentRendering() || ghost->getWindowCornerRadius() <= 0) {
    return;
  }
  const int2 size = WM_window_native_pixel_size(win);
  const int radius = std::min(int(std::round(ghost->getWindowCornerRadius())),
                              std::min(size.x, size.y) / 2);
  /* Clip AFTER the host frost, otherwise that pass fills the transparent
   * corners again. Wayland consumes this alpha; X11 additionally clips input
   * and presentation using its native window shape. */
  const GPUBlend blend = GPU_blend_get();
  const GPUDepthTest depth = GPU_depth_test_get();
  const GPUWriteMask mask = GPU_write_mask_get();
  int scissor[4];
  GPU_scissor_get(scissor);
  GPU_scissor(0, 0, size.x, size.y);
  GPU_matrix_push();
  GPU_matrix_push_projection();
  GPU_matrix_identity_set();
  GPU_matrix_ortho_set(0, float(size.x), 0, float(size.y), -1, 1);
  GPU_depth_test(GPU_DEPTH_NONE);
  GPU_depth_mask(false);
  GPU_color_mask(true, true, true, true);
  GPU_blend(GPU_BLEND_NONE);
  GPUVertFormat *format = immVertexFormat();
  const uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
  immUniformColor4f(0, 0, 0, 0);
  for (int y = 0; y < radius; y++) {
    const float dy = radius - (y + 0.5f);
    const int inset = int(std::ceil(radius - std::sqrt(radius * radius - dy * dy) - 0.5f));
    if (inset > 0) {
      immRectf(pos, 0, y, inset, y + 1);
      immRectf(pos, size.x - inset, y, size.x, y + 1);
      immRectf(pos, 0, size.y - y - 1, inset, size.y - y);
      immRectf(pos, size.x - inset, size.y - y - 1, size.x, size.y - y);
    }
  }
  immUnbindProgram();
  GPU_matrix_pop_projection();
  GPU_matrix_pop();
  GPU_write_mask(mask);
  GPU_depth_test(depth);
  GPU_blend(blend);
  GPU_scissor(scissor[0], scissor[1], scissor[2], scissor[3]);
}
