/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-3.0-or-later */

#pragma once

/** \file
 * \ingroup spagentbubble
 *
 * The seasonal Christmas theme: light snowfall over the open island and the
 * minimised (resting) pill, and a tilted Santa hat on the status pill: on the
 * compact pill's top-left, mirrored onto the resting pill's top-right.
 *
 * One switch drives both, `WindowManager.mixar_christmas_theme` (Python,
 * `agent_bubble/ui/properties/seasonal_theme_props.py`). The hat pokes above
 * the capsule, so while it is worn the pill window is taller by its headroom
 * (#AGENT_XMAS_PILL_HEADROOM, #agent_ui_christmas_rest_headroom) and its OS shape is the capsule plus the hat
 * outline (#agent_ui_christmas_hat_polygons), the same polygons the painter
 * fills, so nothing outside the drawing is frosted and nothing drawn is
 * clipped.
 */

namespace blender {
struct ARegion;
struct bContext;
struct wmWindow;
struct wmWindowManager;

/** Compact pill, logical points at 1x: the capsule keeps its size and the
 * window grows upward by the headroom while the hat is worn. */
inline constexpr int AGENT_XMAS_PILL_W = 90;
inline constexpr int AGENT_XMAS_PILL_CAPSULE_H = 25;
inline constexpr int AGENT_XMAS_PILL_HEADROOM = 15;
/** The hat hangs off the capsule's corner, so the window is also wider by
 * this on the hat's side (left on the compact pill, right on the resting
 * one, scaled like the headroom); the capsule keeps its size and seat. */
inline constexpr int AGENT_XMAS_PILL_SIDE = 10;

/** Resting pill: the hat's headroom is this share of the capsule height
 * (21 points on the 44-point pill, a 1.4x hat). */
inline constexpr float AGENT_XMAS_REST_HEADROOM_RATIO = 21.0f / 44.0f;

/** Pieces of the hat outline: body, fur brim, pom-pom. */
inline constexpr int AGENT_XMAS_HAT_POLYGONS = 3;
inline constexpr int AGENT_XMAS_HAT_MAX_POINTS = 64;

/** The theme switch. False before Python registers it. */
bool agent_ui_christmas_enabled(const wmWindowManager *wm);

/**
 * The hat's outline, y DOWN from the window's top-left, each polygon
 * star-shaped about its centroid. At `scale` 1 it is in compact-pill logical
 * points on the top-left; `mirror_w` > 0 mirrors it onto the top-right of a
 * window that wide (same units as the result). Returns the polygon count;
 * `r_counts[i]` points of polygon i follow each other in `r_xy`.
 */
int agent_ui_christmas_hat_polygons(float (*r_xy)[2],
                                    int r_counts[AGENT_XMAS_HAT_POLYGONS],
                                    float scale = 1.0f,
                                    float mirror_w = 0.0f);

/** Resting pill headroom in logical points for a capsule `capsule_h` tall. */
int agent_ui_christmas_rest_headroom(int capsule_h);
/** Resting pill side margin (right) in logical points for a capsule `capsule_h` tall. */
int agent_ui_christmas_rest_side(int capsule_h);

enum class AgentXmasPillHat { None, Compact, Rest };

/** Where the capsule sits in a pill window, in pixels (x from the left). */
struct AgentXmasCapsule {
  float x;
  float w;
  float h;
};

/**
 * Which hat a pill window of `w` x `h` pixels has room for, read from its
 * shape: the compact pill (90 x 25 plus headroom and side margin) or the
 * elongated resting one. The painter reads the window's own shape rather than
 * the switch, so a frame painted between a toggle and the resize matches the
 * OS shape. `r_capsule` is the capsule's rectangle either way (the whole
 * window without a hat).
 */
AgentXmasPillHat agent_ui_christmas_pill_hat(float w, float h, AgentXmasCapsule *r_capsule);

/** Paint the hat a `w` x `h` pixel pill window has room for (y up). */
void agent_ui_christmas_draw_hat(float w, float h);

/** A few flakes over a resting pill capsule `w` x `capsule_h` pixels (y up). */
void agent_ui_christmas_pill_snow(float w, float capsule_h);

/** Keep snow frames coming for a resting pill window; no-op with the theme off. */
void agent_ui_christmas_snow_arm(const bContext *C, const wmWindow *win);

/**
 * Snowfall over one island region, in that region's overlay pass: the cached
 * region buffer is not repainted, the flakes are composited over it. Each
 * paint schedules the next frame; nothing runs while the island is hidden.
 */
void agent_ui_christmas_snow_draw(const bContext *C, ARegion *region);
void agent_ui_christmas_snow_forget(const void *ghostwin = nullptr);

}  // namespace blender
