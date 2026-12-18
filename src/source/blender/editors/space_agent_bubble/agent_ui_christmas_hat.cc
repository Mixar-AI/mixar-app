/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spagentbubble
 *
 * The Santa hat the status pill wears while the Christmas theme is on, and
 * the switch both seasonal effects read.
 *
 * On the compact pill the hat hangs off the capsule's top-left corner (the
 * window is wider by #AGENT_XMAS_PILL_SIDE there), tilted over the corner, with its tip flopping over to the left, toward the corner. The
 * resting pill wears it mirrored and larger on its top-right, over Mixie's
 * chip, its tip flopping to the right. The outline is defined once: the painter fills it and the window
 * shape (`Mixar_WindowSetCapsuleOrnament`) is cut from the same polygons.
 */

#include <algorithm>
#include <cmath>

#include "DNA_windowmanager_types.h"

#include "GPU_immediate.hh"
#include "GPU_state.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "agent_ui_christmas.hh"

namespace blender {

bool agent_ui_christmas_enabled(const wmWindowManager *wm)
{
  if (wm == nullptr) {
    return false;
  }
  PointerRNA ptr = RNA_id_pointer_create(const_cast<ID *>(&wm->id));
  PropertyRNA *prop = RNA_struct_find_property(&ptr, "mixar_christmas_theme");
  return prop && RNA_property_type(prop) == PROP_BOOLEAN && RNA_property_boolean_get(&ptr, prop);
}

namespace {

/* Hat space: brim centre at the origin, v up, logical points. The brim
 * centre is placed in WINDOW points, whose left #AGENT_XMAS_PILL_SIDE points
 * are the margin the hat hangs into. */
constexpr float HAT_TILT = 0.4538f; /* 26 degrees, counter-clockwise: down over the corner. */
constexpr float HAT_CX = 19.0f;
constexpr float HAT_CY = float(AGENT_XMAS_PILL_HEADROOM) + 3.5f; /* Brim hooked over the corner. */

constexpr int BODY_EDGE_SAMPLES = 8;
constexpr int BRIM_CAP_SAMPLES = 7;
constexpr int POM_SAMPLES = 14;

/* Elongated windows (the resting pill) are wider than 4:1; with the hat's
 * headroom they stay under this, without it well over it (6.8 and up). */
constexpr float REST_HAT_MAX_ASPECT = 5.6f;

struct Seat {
  float scale;
  float mirror_w;
};

/* Hat space -> pill window, y down: compact-pill logical points times
 * `scale`, mirrored onto the right edge when `mirror_w` is set. */
void place(const Seat &seat, const float u, const float v, float r_xy[2])
{
  const float c = std::cos(HAT_TILT);
  const float s = std::sin(HAT_TILT);
  /* The outline below is drawn with the tip flopping to +u; flip it so the
   * tip bends the other way, keeping the tilt. */
  const float uf = -u;
  const float x = (HAT_CX + uf * c - v * s) * seat.scale;
  r_xy[0] = seat.mirror_w > 0.0f ? seat.mirror_w - x : x;
  r_xy[1] = (HAT_CY - (uf * s + v * c)) * seat.scale;
}

float bezier(const float a, const float b, const float c, const float t)
{
  const float k = 1.0f - t;
  return k * k * a + 2.0f * k * t * b + t * t * c;
}

/* Fan from `anchor` plus a one-pixel feather outward: an anti-aliased fill of
 * a star-shaped outline in a single draw (the same recipe as the pill cat). */
void fill_star(const float (*pts)[2],
               const int count,
               const float anchor[2],
               const float feather,
               const float col[4])
{
  GPUVertFormat *format = immVertexFormat();
  const uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
  const uint color = GPU_vertformat_attr_add(
      format, "color", gpu::VertAttrType::SFLOAT_32_32_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_SMOOTH_COLOR);
  immBegin(GPU_PRIM_TRIS, count * 9);
  auto vertex = [&](const float x, const float y, const float alpha) {
    immAttr4f(color, col[0], col[1], col[2], alpha);
    immVertex2f(pos, x, y);
  };
  for (int i = 0; i < count; i++) {
    const float *a = pts[i];
    const float *b = pts[(i + 1) % count];
    float outer[2][2];
    for (int k = 0; k < 2; k++) {
      const float *p = k == 0 ? a : b;
      const float dx = p[0] - anchor[0];
      const float dy = p[1] - anchor[1];
      const float f = feather / std::max(0.001f, std::sqrt(dx * dx + dy * dy));
      outer[k][0] = p[0] + dx * f;
      outer[k][1] = p[1] + dy * f;
    }
    vertex(anchor[0], anchor[1], col[3]);
    vertex(a[0], a[1], col[3]);
    vertex(b[0], b[1], col[3]);
    vertex(a[0], a[1], col[3]);
    vertex(outer[0][0], outer[0][1], 0.0f);
    vertex(outer[1][0], outer[1][1], 0.0f);
    vertex(a[0], a[1], col[3]);
    vertex(outer[1][0], outer[1][1], 0.0f);
    vertex(b[0], b[1], col[3]);
  }
  immEnd();
  immUnbindProgram();
}

}  // namespace

int agent_ui_christmas_hat_polygons(float (*r_xy)[2],
                                    int r_counts[AGENT_XMAS_HAT_POLYGONS],
                                    const float scale,
                                    const float mirror_w)
{
  const Seat seat{scale, mirror_w};
  int n = 0;

  /* Body: up the right edge to the drooping tip, back down the bulging left
   * edge; the base closes under the brim. Star-shaped about its centroid. */
  const int body_start = n;
  for (int i = 0; i < BODY_EDGE_SAMPLES; i++) {
    const float t = float(i) / float(BODY_EDGE_SAMPLES - 1);
    place(seat, bezier(10.0f, 5.5f, 11.0f, t), bezier(1.5f, 6.0f, 9.0f, t), r_xy[n++]);
  }
  for (int i = 1; i < BODY_EDGE_SAMPLES; i++) {
    const float t = float(i) / float(BODY_EDGE_SAMPLES - 1);
    place(seat, bezier(11.0f, -7.0f, -10.0f, t), bezier(9.0f, 12.0f, 1.5f, t), r_xy[n++]);
  }
  r_counts[0] = n - body_start;

  /* Fur brim: a stadium across the base. */
  const int brim_start = n;
  constexpr float brim_half = 11.5f;
  constexpr float brim_r = 2.6f;
  for (int side = 0; side < 2; side++) {
    const float cu = side == 0 ? brim_half - brim_r : -(brim_half - brim_r);
    const float a0 = side == 0 ? -float(M_PI_2) : float(M_PI_2);
    for (int i = 0; i < BRIM_CAP_SAMPLES; i++) {
      const float a = a0 + float(M_PI) * float(i) / float(BRIM_CAP_SAMPLES - 1);
      place(seat, cu + brim_r * std::cos(a), brim_r * std::sin(a), r_xy[n++]);
    }
  }
  r_counts[1] = n - brim_start;

  /* Pom-pom over the tip. */
  const int pom_start = n;
  for (int i = 0; i < POM_SAMPLES; i++) {
    const float a = 2.0f * float(M_PI) * float(i) / float(POM_SAMPLES);
    place(seat, 11.6f + 3.1f * std::cos(a), 8.6f + 3.1f * std::sin(a), r_xy[n++]);
  }
  r_counts[2] = n - pom_start;

  return AGENT_XMAS_HAT_POLYGONS;
}

int agent_ui_christmas_rest_headroom(const int capsule_h)
{
  return int(std::lround(float(capsule_h) * AGENT_XMAS_REST_HEADROOM_RATIO));
}

int agent_ui_christmas_rest_side(const int capsule_h)
{
  return int(std::lround(float(agent_ui_christmas_rest_headroom(capsule_h)) *
                         float(AGENT_XMAS_PILL_SIDE) / float(AGENT_XMAS_PILL_HEADROOM)));
}

AgentXmasPillHat agent_ui_christmas_pill_hat(const float w, const float h, AgentXmasCapsule *r_capsule)
{
  *r_capsule = AgentXmasCapsule{0.0f, w, h};
  if (w <= 0.0f || h <= 0.0f) {
    return AgentXmasPillHat::None;
  }
  /* The side margin is the headroom's share, in this window's pixels. */
  const float side_per_headroom = float(AGENT_XMAS_PILL_SIDE) / float(AGENT_XMAS_PILL_HEADROOM);
  if (w > h * 4.0f) {
    /* Resting pill: 304 x 44 (Sketch 352 x 52) plain, 318 x 65 with the hat. */
    if (w > h * REST_HAT_MAX_ASPECT) {
      return AgentXmasPillHat::None;
    }
    const float capsule_h = h / (1.0f + AGENT_XMAS_REST_HEADROOM_RATIO);
    const float side = (h - capsule_h) * side_per_headroom;
    *r_capsule = AgentXmasCapsule{0.0f, w - side, capsule_h};
    return AgentXmasPillHat::Rest;
  }
  /* Plain compact pill: 90 x 25; with the hat: 100 x 40. Split the difference. */
  const bool tall = h * float(AGENT_XMAS_PILL_W + AGENT_XMAS_PILL_SIDE) >=
                    w * (float(AGENT_XMAS_PILL_CAPSULE_H) + 0.5f * AGENT_XMAS_PILL_HEADROOM);
  if (!tall) {
    return AgentXmasPillHat::None;
  }
  const float capsule_h = h * float(AGENT_XMAS_PILL_CAPSULE_H) /
                          float(AGENT_XMAS_PILL_CAPSULE_H + AGENT_XMAS_PILL_HEADROOM);
  const float side = (h - capsule_h) * side_per_headroom;
  *r_capsule = AgentXmasCapsule{side, w - side, capsule_h};
  return AgentXmasPillHat::Compact;
}

void agent_ui_christmas_draw_hat(const float w, const float h)
{
  AgentXmasCapsule capsule;
  const AgentXmasPillHat hat = agent_ui_christmas_pill_hat(w, h, &capsule);
  if (hat == AgentXmasPillHat::None) {
    return;
  }
  /* Whatever the hat's headroom is in this window, in pixels, over the
   * compact hat's 15 points. */
  const float scale = (h - capsule.h) / float(AGENT_XMAS_PILL_HEADROOM);

  float xy[AGENT_XMAS_HAT_MAX_POINTS][2];
  int counts[AGENT_XMAS_HAT_POLYGONS];
  const int polygons = agent_ui_christmas_hat_polygons(
      xy, counts, scale, hat == AgentXmasPillHat::Rest ? w : 0.0f);
  /* Y down -> this window's pixels, y up. */
  int total = 0;
  for (int p = 0; p < polygons; p++) {
    total += counts[p];
  }
  for (int i = 0; i < total; i++) {
    xy[i][1] = h - xy[i][1];
  }

  const float red[4] = {0.82f, 0.11f, 0.14f, 1.0f};
  const float fur[4] = {0.97f, 0.97f, 0.95f, 1.0f};
  const float *colors[AGENT_XMAS_HAT_POLYGONS] = {red, fur, fur};

  GPU_blend(GPU_BLEND_ALPHA);
  int start = 0;
  for (int p = 0; p < polygons; p++) {
    float anchor[2] = {0.0f, 0.0f};
    for (int i = 0; i < counts[p]; i++) {
      anchor[0] += xy[start + i][0] / float(counts[p]);
      anchor[1] += xy[start + i][1] / float(counts[p]);
    }
    fill_star(&xy[start], counts[p], anchor, 1.0f, colors[p]);
    start += counts[p];
  }
}

}  // namespace blender
