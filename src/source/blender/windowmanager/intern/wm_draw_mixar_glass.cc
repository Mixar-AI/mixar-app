/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Windows DWM and X11 cannot reliably frost the parent's GPU viewport. Keep
 * that completed host framebuffer on the GPU and composite its blurred pixels
 * under the island's premultiplied UI. The final window pixels are opaque, so
 * this also works when the native compositor does not provide background blur.
 */

#include "wm_draw_mixar_glass.hh"

#if defined(WIN32) || defined(__linux__)

#  include "wm_draw_mixar_glass_sync.hh"
#  include "wm_glass_crop.hh"
#  include "GPU_mixar_crop.hh"
#  include "WM_stall_monitor.hh"
#  include "wm_glass_schedule.hh"
#  include "BLI_time.hh"
#  include <map>
#  include <algorithm>
#  include <cmath>
#  include "BKE_screen.hh"
#  include "BKE_global.hh"
#  include <cstdio>
#  include "BLI_listbase.hh"
#  include "DNA_screen_types.h"
#  include "DNA_space_enums.h"
#  include "DNA_windowmanager_types.h"
#  include "ED_mixar_glass.hh"
#  include "ED_space_api.hh"
#  include "GHOST_IWindow.hh"
#  include "GHOST_Rect.hh"
#  include "GPU_context.hh"
#  include "GPU_framebuffer.hh"
#  include "GPU_immediate.hh"
#  include "GPU_matrix.hh"
#  include "GPU_state.hh"
#  include "GPU_texture.hh"
#  include "WM_api.hh"

#ifdef WIN32
extern "C" bool Mixar_TakeWindowPlacementChange();
extern "C" bool Mixar_WindowIsVisible(void *window_handle);
#endif

namespace blender {
namespace {

struct HostBackdrop {
  GlassCrop requested, crop;
  GHOST_Rect bounds;
  bool measured = false, visible = false;
  int2 extent = int2(0);
  bool dirty = false, transient = false, ready = false;
  GPUOffScreen *capture = nullptr;
  gpu::Texture *blurred = nullptr;
};

/* FBOs remain in their host context. Only textures cross window contexts.
 * A file load can replace wmWindow while retaining its GPU context. Key these
 * resources by that stable identity so its eventual teardown releases them. */
std::map<GPUContext *, HostBackdrop> host_backdrops;
struct Placement {
  GPUContext *host;
  GHOST_Rect offset;
};
std::map<GPUContext *, Placement> consumer_bounds;
GlassSchedule placement_schedule;
MixarGlassSync glass_sync;

GPUContext *window_context(const wmWindow *win)
{
  return win != nullptr ? static_cast<GPUContext *>(win->runtime->gpuctx) : nullptr;
}

bool is_glass_window(const wmWindow *win)
{
  const bScreen *screen = WM_window_get_active_screen(win);
  if (screen == nullptr) {
    return false;
  }
  for (const ScrArea &area : screen->areabase) {
    if (area.spacetype == SPACE_AGENT_BUBBLE) {
#ifdef __linux__
      /* Wayland deliberately does not expose global window coordinates. Use
       * real compositor alpha there, not an incorrectly aligned host image. */
      const auto *ghost = static_cast<GHOST_IWindow *>(win->runtime->ghostwin);
      return (WM_capabilities_flag() & WM_CAPABILITY_WINDOW_POSITION) && ghost &&
             ghost->supportsTransparentRendering();
#else
      return true;
#endif
    }
  }
  return false;
}

bool is_visible(const wmWindow *win)
{
  const auto *ghost = static_cast<GHOST_IWindow *>(win->runtime->ghostwin);
  if (ghost == nullptr || ghost->getState() == GHOST_kWindowStateMinimized) {
    return false;
  }
#ifdef WIN32
  return Mixar_WindowIsVisible(win->runtime->ghostwin);
#else
  return true;
#endif
}

wmWindow *host_window(wmWindowManager *wm, wmWindow *win)
{
  if (is_glass_window(win)) {
    /* An existing island can be natively reparented to another main window
     * without changing Blender's original window hierarchy. */
    wmWindow *host = ED_agent_bubble_host_window_get(wm);
    if (host != nullptr && !is_glass_window(host)) {
      return host;
    }
  }
  /* The status pill can be a child of the island rather than the viewport. */
  while (win->parent != nullptr) {
    win = win->parent;
  }
  return is_glass_window(win) ? nullptr : win;
}

GHOST_Rect client_bounds(const wmWindow *win)
{
  GHOST_Rect bounds;
  static_cast<GHOST_IWindow *>(win->runtime->ghostwin)->getClientBounds(bounds);
  return bounds;
}

void release_backdrop(HostBackdrop &backdrop)
{
  if (backdrop.capture != nullptr) {
    GPU_offscreen_free(backdrop.capture);
  }
  if (backdrop.blurred != nullptr) {
    GPU_texture_free(backdrop.blurred);
  }
  backdrop.capture = nullptr;
  backdrop.blurred = nullptr;
  backdrop.ready = false;
}

void redraw_consumers(wmWindowManager *wm, wmWindow *host)
{
  for (wmWindow &win : wm->windows) {
    const auto child = consumer_bounds.find(window_context(&win));
    if (child != consumer_bounds.end() && child->second.host == window_context(host) &&
        WM_window_get_active_screen(&win))
    {
      if (G.debug & G_DEBUG_EVENTS) {
        printf("Mixar island screen source=host_capture\n");
      }
      WM_window_get_active_screen(&win)->do_draw = true;
    }
  }
}

void capture_host(wmWindowManager *wm, wmWindow *win)
{
  const auto found = host_backdrops.find(window_context(win));
  if (found == host_backdrops.end() || !found->second.dirty) {
    return;
  }
  HostBackdrop &backdrop = found->second;
  const GlassCrop rect = backdrop.requested;
  const int2 size(rect.width(), rect.height());
  backdrop.ready = false;
  if (!rect.valid() || WM_window_native_pixel_size(win) != backdrop.extent) {
    return;
  }
  /* On allocation failure retry at the next real host repaint, without
   * continuously forcing new frames under memory pressure. */
  backdrop.crop = rect;
  Mixar_StallScope capture_scope("gpu", "glass_crop");
  {
    Mixar_StallScope wait_scope("gpu", "glass_writer_wait");
    glass_sync.wait_for_access();
  }
  gpu::FrameBuffer *window_fb = GPU_framebuffer_active_get();
  int viewport[4], scissor[4];
  GPU_viewport_size_get_i(viewport);
  GPU_scissor_get(scissor);

  if (backdrop.capture != nullptr &&
      (GPU_offscreen_width(backdrop.capture) != size.x ||
       GPU_offscreen_height(backdrop.capture) != size.y))
  {
    release_backdrop(backdrop);
  }
  if (backdrop.capture == nullptr) {
    backdrop.capture = GPU_offscreen_create(size.x,
                                            size.y,
                                            false,
                                            gpu::TextureFormat::UNORM_8_8_8_8,
                                            GPU_TEXTURE_USAGE_SHADER_READ,
                                            false,
                                            nullptr);
  }
  if (backdrop.capture != nullptr) {
    gpu::FrameBuffer *capture_fb;
    gpu::Texture *capture_texture, *depth_texture;
    GPU_offscreen_viewport_data_get(
        backdrop.capture, &capture_fb, &capture_texture, &depth_texture);
    GPU_scissor(0, 0, size.x, size.y);
    const bool copied = GPU_mixar_color_crop(window_fb, capture_fb, rect.x, rect.y);
    GPU_framebuffer_bind(window_fb);

    ui::MixarGlassSource source;
    source.texture = copied ? capture_texture : nullptr;
    source.width = size.x;
    source.height = size.y;
    source.rect = {0, size.x, 0, size.y};
    const ui::MixarGlassBackdrop blurred = ui::mixar_glass_backdrop_prepare(source, 16.0f);
    if (blurred.valid()) {
      const int width = GPU_texture_width(blurred.texture);
      const int height = GPU_texture_height(blurred.texture);
      if (backdrop.blurred != nullptr &&
          (GPU_texture_width(backdrop.blurred) != width ||
           GPU_texture_height(backdrop.blurred) != height))
      {
        GPU_texture_free(backdrop.blurred);
        backdrop.blurred = nullptr;
      }
      if (backdrop.blurred == nullptr) {
        backdrop.blurred = GPU_texture_create_2d("Mixar host frost",
                                                 width,
                                                 height,
                                                 1,
                                                 gpu::TextureFormat::UNORM_8_8_8_8,
                                                 GPU_TEXTURE_USAGE_GENERAL,
                                                 nullptr);
      }
      if (backdrop.blurred != nullptr) {
        /* The blur kit's texture is scratch space. Retain this host's result. */
        GPU_texture_copy(backdrop.blurred, blurred.texture);
        backdrop.ready = true;
        redraw_consumers(wm, win);
      }
    }
  }
  GPU_framebuffer_bind(window_fb);
  GPU_viewport(viewport[0], viewport[1], viewport[2], viewport[3]);
  GPU_scissor(scissor[0], scissor[1], scissor[2], scissor[3]);
  /* Publish even a failed capture: allocation/blur may have submitted work. */
  glass_sync.signal();
}

void draw_solid(const int2 size, const float value)
{
  GPUVertFormat *format = immVertexFormat();
  const uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
  immUniformColor4f(value, value, value, 1.0f);
  immRectf(pos, 0.0f, 0.0f, float(size.x), float(size.y));
  immUnbindProgram();
}

void composite_backdrop(wmWindowManager * /*wm*/, wmWindow *win)
{
  const auto child = consumer_bounds.find(window_context(win));
  const auto found = child == consumer_bounds.end() ? host_backdrops.end() :
                                                      host_backdrops.find(child->second.host);
  gpu::Texture *texture = found != host_backdrops.end() && found->second.ready ?
                              found->second.blurred : nullptr;
  if (texture != nullptr) {
    Mixar_StallScope scope("gpu", "glass_reader_wait");
    glass_sync.wait_for_access();
  }
  const int2 size = WM_window_native_pixel_size(win);
  const GPUBlend blend = GPU_blend_get();
  const GPUDepthTest depth = GPU_depth_test_get();
  const GPUWriteMask write_mask = GPU_write_mask_get();
  int viewport[4], scissor[4];
  GPU_viewport_size_get_i(viewport);
  GPU_scissor_get(scissor);
  GPU_viewport(0, 0, size.x, size.y);
  GPU_scissor(0, 0, size.x, size.y);
  GPU_matrix_push();
  GPU_matrix_push_projection();
  GPU_matrix_identity_set();
  GPU_matrix_ortho_set(0.0f, float(size.x), 0.0f, float(size.y), -1.0f, 1.0f);
  GPU_depth_test(GPU_DEPTH_NONE);
  GPU_depth_mask(false);
  GPU_color_mask(true, true, true, true);
  GPU_blend(GPU_BLEND_ALPHA_UNDER_PREMUL);

  if (texture != nullptr) {
    const GHOST_Rect &host_rect = found->second.bounds;
    const GHOST_Rect &rect = child->second.offset;
    const float host_width = float(host_rect.getWidth());
    const float host_height = float(host_rect.getHeight());
    if (host_width > 0.0f && host_height > 0.0f) {
      /* Native bounds are physical desktop pixels with a top-left origin.
       * UVs are bottom-left. Ratios also handle different monitor DPI scales. */
      const GlassCrop &crop = found->second.crop;
      const float sx = found->second.extent.x / host_width;
      const float sy = found->second.extent.y / host_height;
      const float u0 = crop.u(rect.l_ * sx);
      const float u1 = crop.u(rect.r_ * sx);
      const float v0 = crop.v(-rect.b_ * sy);
      const float v1 = crop.v(-rect.t_ * sy);
      GPUVertFormat *format = immVertexFormat();
      const uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
      const uint uv = GPU_vertformat_attr_add(format, "texCoord", gpu::VertAttrType::SFLOAT_32_32);
      GPUSamplerState sampler = GPUSamplerState::default_sampler();
      sampler.filtering = GPU_SAMPLER_FILTERING_LINEAR;
      immBindBuiltinProgram(GPU_SHADER_3D_IMAGE);
      immBindTextureSampler("image", texture, sampler);
      immBegin(GPU_PRIM_TRI_FAN, 4);
      immAttr2f(uv, u0, v0);
      immVertex2f(pos, 0.0f, 0.0f);
      immAttr2f(uv, u1, v0);
      immVertex2f(pos, float(size.x), 0.0f);
      immAttr2f(uv, u1, v1);
      immVertex2f(pos, float(size.x), float(size.y));
      immAttr2f(uv, u0, v1);
      immVertex2f(pos, 0.0f, float(size.y));
      immEnd();
      immUnbindProgram();
      GPU_texture_unbind(texture);
    }
  }
  /* Fill any missing host/alpha with charcoal; preserve already drawn UI. */
  draw_solid(size, 0.07f);
  /* Rounded HWND regions clip the exterior. Present an opaque interior. */
  GPU_blend(GPU_BLEND_NONE);
  GPU_color_mask(false, false, false, true);
  draw_solid(size, 0.0f);
  if (texture != nullptr) {
    glass_sync.signal();
  }

  GPU_matrix_pop_projection();
  GPU_matrix_pop();
  GPU_write_mask(write_mask);
  GPU_depth_test(depth);
  GPU_blend(blend);
  GPU_viewport(viewport[0], viewport[1], viewport[2], viewport[3]);
  GPU_scissor(scissor[0], scissor[1], scissor[2], scissor[3]);
}

}  // namespace

#ifdef __linux__
#  include "wm_glass_corners.inc"
#endif

void wm_glass_placement_changed()
{
  placement_schedule.dirty = true;
}

#include "wm_glass_placement.inc"

void wm_glass_begin(wmWindowManager *wm, wmWindow *win)
{
  const auto found = host_backdrops.find(window_context(win));
  if (found != host_backdrops.end() && found->second.requested.valid()) {
    HostBackdrop &b = found->second;
    const bool previous = b.transient;
    b.dirty = wm_glass_damage(wm, win, b.requested, b.transient) || previous || !b.ready;
  }
}

void wm_draw_mixar_glass(wmWindowManager *wm, wmWindow *win)
{
  if (is_glass_window(win)) {
    composite_backdrop(wm, win);
  }
  else {
    capture_host(wm, win);
  }
#ifdef __linux__
  clip_linux_window_corners(win);
#endif
}

void wm_draw_mixar_glass_free(wmWindow *win)
{
  wm_glass_placement_changed();
  consumer_bounds.erase(window_context(win));
  for (auto it = consumer_bounds.begin(); it != consumer_bounds.end();) {
    if (it->second.host == window_context(win)) {
      it = consumer_bounds.erase(it);
    }
    else {
      ++it;
    }
  }
  const auto found = host_backdrops.find(window_context(win));
  /* GL readers already flushed a shareable fence after sampling. Only an
   * owner freeing textures must consume it. Leave it for the next user. */
  if (found == host_backdrops.end() && GPU_backend_get_type() == GPU_BACKEND_OPENGL) {
    return;
  }
  glass_sync.drain();
  if (found != host_backdrops.end()) {
    release_backdrop(found->second);
    host_backdrops.erase(found);
    /* Shared blur scratch owns FBOs here. Other hosts keep their own textures. */
    ui::mixar_glass_free();
  }
  if (!host_backdrops.empty()) {
    /* Carry the dependency to surviving contexts; the last host drains it. */
    glass_sync.signal();
  }
}

}  // namespace blender

#else

namespace blender {
void wm_glass_placement_changed() {}
void wm_draw_mixar_glass_update(wmWindowManager * /*wm*/) {}
void wm_draw_mixar_glass(wmWindowManager * /*wm*/, wmWindow * /*win*/) {}
void wm_draw_mixar_glass_free(wmWindow * /*win*/) {}
}  // namespace blender

#endif
