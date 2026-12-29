/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spagentbubble
 *
 * Light snowfall over the open Agent island and the resting pill (Christmas
 * theme).
 *
 * Cost model, per the island's performance contract:
 * - Flakes are a pure function of time and index: no simulation state, no
 *   allocation, nothing written anywhere.
 * - They are painted in each island region's OVERLAY pass, which composites
 *   over the cached region buffers. The transcript, composer and tab strip
 *   are never re-laid-out or repainted for a snow frame.
 * - One one-shot timer asks for the next composite (`WM_paint_cursor_tag_redraw`,
 *   the same composite-only repaint the viewport halo uses). Only a paint
 *   re-arms it, so a hidden, minimised or closed island, or the theme being
 *   switched off, stops the frames on the next tick.
 * - The resting pill repaints its capsule on every composite anyway; its few
 *   flakes are painted by the pill painter, between the bed and Mixie's chip,
 *   and the same timer drives them.
 */

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>

#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_main.hh"

#include "BLI_listbase.hh"
#include "BLI_rect.hh"
#include "BLI_time.hh"
#include "BLI_timer.hh"

#include "DNA_screen_types.h"
#include "DNA_userdef_types.h"
#include "DNA_windowmanager_types.h"

#include "GPU_immediate.hh"
#include "GPU_state.hh"

#include "WM_api.hh"

#include "agent_ui_christmas.hh"

#if defined(__APPLE__) || defined(_WIN32)
extern "C" bool Mixar_WindowCanAnimate(void *window_handle);
#endif

namespace blender {
namespace {

/* Snow falls slowly (at most ~1.5 logical points a frame); 20 frames a
 * second is smooth for it and keeps the composite cost low. */
constexpr double SNOW_FRAME_SECONDS = 1.0 / 20.0;
/* "Just some showers": one flake per this many square logical points. */
constexpr float SNOW_AREA_PER_FLAKE = 7000.0f;
constexpr int SNOW_MIN_FLAKES = 10;
constexpr int SNOW_MAX_FLAKES = 48;
constexpr int SNOW_SEGMENTS = 8;
/* The resting pill gets a light dusting, not a storm. */
constexpr int SNOW_PILL_FLAKES = 7;
constexpr float SNOW_PILL_CAPSULE_PT = 44.0f;

char timer_identity;
/* Borrowed identity of the island window the last snow frame painted into;
 * resolved against live windows on every tick, never dereferenced. */
const void *owner_ghost = nullptr;

uintptr_t timer_id()
{
  return uintptr_t(&timer_identity);
}

double tick(uintptr_t /*id*/, void * /*data*/)
{
  if (G_MAIN == nullptr || owner_ghost == nullptr) {
    return -1.0;
  }
  for (wmWindowManager &wm : G_MAIN->wm) {
    if (!agent_ui_christmas_enabled(&wm)) {
      break;
    }
    for (wmWindow &win : wm.windows) {
      if (win.runtime->ghostwin != owner_ghost) {
        continue;
      }
#if defined(__APPLE__) || defined(_WIN32)
      if (!Mixar_WindowCanAnimate(win.runtime->ghostwin)) {
        break;
      }
#endif
      if (G.debug & G_DEBUG_EVENTS) {
        printf("Mixar island cursor source=snow\n");
      }
      WM_paint_cursor_tag_redraw(&win, nullptr);
      break;
    }
    break;
  }
  /* One-shot: the composite this asked for arms the next frame. */
  return -1.0;
}

float hash01(uint32_t x)
{
  x ^= x >> 16;
  x *= 0x7feb352dU;
  x ^= x >> 15;
  x *= 0x846ca68bU;
  x ^= x >> 16;
  return float(x & 0xFFFFFFu) / float(0x1000000u);
}

float rand_of(const int flake, const int channel)
{
  return hash01(uint32_t(flake) * 0x9E3779B9U + uint32_t(channel) * 0x85EBCA6BU + 1U);
}

struct Flake {
  float x, y, r, alpha;
};

/** Flake `i` at time `now`, in window pixels (y up). */
Flake flake_at(const int i, const double now, const float win_w, const float win_h, const float scale)
{
  const float depth = rand_of(i, 0);
  /* Nearer flakes are larger, brighter and faster: a little parallax. */
  const float radius = (1.1f + 1.8f * depth) * scale;
  const double speed = double((11.0f + 20.0f * depth) * scale);
  const float margin = 6.0f * scale;
  const double span = double(win_h + 2.0f * margin);

  const double fallen = std::fmod(now * speed + double(rand_of(i, 5)) * span, span);
  const float sway = (2.0f + 5.0f * rand_of(i, 3)) * scale;
  const double freq = 0.35 + 0.5 * double(rand_of(i, 4));
  const double phase = 2.0 * M_PI * double(rand_of(i, 2));

  Flake f;
  f.x = rand_of(i, 1) * win_w + sway * float(std::sin(now * freq + phase));
  f.y = win_h + margin - float(fallen);
  f.r = radius;
  /* Fade in under the top edge and out above the bottom edge. */
  const float edge = float(span) * 0.1f;
  const float fade = std::clamp(std::min(float(fallen), float(span - fallen)) / edge, 0.0f, 1.0f);
  /* Washed out: soft, half-transparent flakes, never a bright white dot. */
  f.alpha = (0.22f + 0.26f * depth) * fade;
  return f;
}

/* Premultiplied flakes, left in GPU_BLEND_ALPHA_PREMULT: the island's and the
 * pill's framebuffers are premultiplied washes the platform frost is
 * composited beneath. */
void paint_flakes(const Flake *visible, const int n)
{
  if (n <= 0) {
    return;
  }
  GPU_blend(GPU_BLEND_ALPHA_PREMULT);
  GPUVertFormat *format = immVertexFormat();
  const uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
  const uint color = GPU_vertformat_attr_add(
      format, "color", gpu::VertAttrType::SFLOAT_32_32_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_SMOOTH_COLOR);
  immBegin(GPU_PRIM_TRIS, n * SNOW_SEGMENTS * 9);
  for (int k = 0; k < n; k++) {
    const Flake &f = visible[k];
    const float a = f.alpha;
    auto vertex = [&](const float x, const float y, const float alpha) {
      immAttr4f(color, 0.80f * alpha, 0.83f * alpha, 0.88f * alpha, alpha);
      immVertex2f(pos, x, y);
    };
    const float outer = f.r + 1.0f;
    for (int s = 0; s < SNOW_SEGMENTS; s++) {
      const float a0 = 2.0f * float(M_PI) * float(s) / float(SNOW_SEGMENTS);
      const float a1 = 2.0f * float(M_PI) * float(s + 1) / float(SNOW_SEGMENTS);
      const float c0 = std::cos(a0), s0 = std::sin(a0);
      const float c1 = std::cos(a1), s1 = std::sin(a1);
      vertex(f.x, f.y, a);
      vertex(f.x + c0 * f.r, f.y + s0 * f.r, a);
      vertex(f.x + c1 * f.r, f.y + s1 * f.r, a);
      vertex(f.x + c0 * f.r, f.y + s0 * f.r, a);
      vertex(f.x + c0 * outer, f.y + s0 * outer, 0.0f);
      vertex(f.x + c1 * outer, f.y + s1 * outer, 0.0f);
      vertex(f.x + c0 * f.r, f.y + s0 * f.r, a);
      vertex(f.x + c1 * outer, f.y + s1 * outer, 0.0f);
      vertex(f.x + c1 * f.r, f.y + s1 * f.r, a);
    }
  }
  immEnd();
  immUnbindProgram();
}

void arm(const void *ghostwin)
{
  owner_ghost = ghostwin;
  if (!BLI_timer_is_registered(timer_id())) {
    BLI_timer_register(timer_id(), tick, nullptr, nullptr, SNOW_FRAME_SECONDS, false);
  }
}

}  // namespace

void agent_ui_christmas_snow_draw(const bContext *C, ARegion *region)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = CTX_wm_window(C);
  if (region == nullptr || win == nullptr || win->runtime->ghostwin == nullptr ||
      !agent_ui_christmas_enabled(wm))
  {
    return;
  }
  const float win_w = float(WM_window_native_pixel_x(win));
  const float win_h = float(WM_window_native_pixel_y(win));
  if (win_w <= 0.0f || win_h <= 0.0f) {
    return;
  }
  const float scale = UI_SCALE_FAC;
  const double now = BLI_time_now_seconds();
  const int count = std::clamp(
      int(win_w * win_h / (SNOW_AREA_PER_FLAKE * scale * scale)), SNOW_MIN_FLAKES, SNOW_MAX_FLAKES);

  /* Only the flakes over this region's band; the overlay viewport is the
   * region, in its own pixel space. */
  const rcti &rect = region->winrct;
  Flake visible[SNOW_MAX_FLAKES];
  int n = 0;
  for (int i = 0; i < count; i++) {
    Flake f = flake_at(i, now, win_w, win_h, scale);
    const float pad = f.r + 1.0f;
    if (f.alpha <= 0.01f || f.x + pad < rect.xmin || f.x - pad > rect.xmax + 1 ||
        f.y + pad < rect.ymin || f.y - pad > rect.ymax + 1)
    {
      continue;
    }
    f.x -= float(rect.xmin);
    f.y -= float(rect.ymin);
    visible[n++] = f;
  }

  paint_flakes(visible, n);
  if (n > 0) {
    GPU_blend(GPU_BLEND_NONE);
  }

  /* Every island region paints an overlay per composite; the first one arms
   * the frame and the rest find it registered. */
  arm(win->runtime->ghostwin);
}

void agent_ui_christmas_pill_snow(const float w, const float capsule_h)
{
  if (w <= 0.0f || capsule_h <= 0.0f) {
    return;
  }
  const float scale = capsule_h / SNOW_PILL_CAPSULE_PT;
  const double now = BLI_time_now_seconds();
  Flake flakes[SNOW_PILL_FLAKES];
  int n = 0;
  for (int i = 0; i < SNOW_PILL_FLAKES; i++) {
    /* Smaller than the island's: the capsule is only 44 points tall. */
    Flake f = flake_at(i, now, w, capsule_h, scale * 0.8f);
    if (f.alpha > 0.01f) {
      flakes[n++] = f;
    }
  }
  paint_flakes(flakes, n);
}

void agent_ui_christmas_snow_arm(const bContext *C, const wmWindow *win)
{
  if (win != nullptr && win->runtime->ghostwin != nullptr &&
      agent_ui_christmas_enabled(CTX_wm_manager(C)))
  {
    arm(win->runtime->ghostwin);
  }
}

void agent_ui_christmas_snow_forget(const void *ghostwin)
{
  if (ghostwin != nullptr && ghostwin != owner_ghost) {
    return;
  }
  BLI_timer_unregister(timer_id());
  owner_ghost = nullptr;
}

}  // namespace blender
