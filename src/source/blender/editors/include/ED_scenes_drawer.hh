/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup edscr
 *
 * Hit geometry for the scene tab rail: the column of vertical scene tabs, and
 * the "+" below them, floating over the LEFT edge of the window's main 3D View
 * in Zen and Engine workspaces alike (the moodboard tab's counterpart,
 * `ED_moodboard_drawer.hh`). Lives in `editors/include` so screen layout and
 * event routing share one expression with the View3D rail without a screen →
 * space_view3d link.
 *
 * The rail lists the scene tabs of the parallel-scenes feature (one Blender
 * Scene + one agent chat each). Python owns the list
 * (`wm.mixar_scene_tabs`, `space_mixie_chat/ui/properties/scene_tabs_props.py`);
 * C paints it and turns clicks into the Python scene-tab operators.
 */

#pragma once

#include <string>
#include <vector>

#include "BLI_listbase_iterator.hh"
#include "BLI_rect.hh"

#include "DNA_screen_types.h"
#include "DNA_space_types.h"

namespace blender {

/** Region type the rail occupies on the 3D View. `TOOL_PROPS` is the
 * moodboard drawer; the navigation bar type is unused by View3D. The names
 * keep "drawer": the region, RNA and keymap predate the rail. */
#define VIEW3D_SCENES_DRAWER_REGION_TYPE RGN_TYPE_NAV_BAR

/** Mirrors `scene_tabs_props.TAB_STATUS` (Python). */
enum class ScenesDrawerTabStatus : int8_t {
  Idle = 0,
  Working = 1,
  Waiting = 2,
  Done = 3,
};

/** One scene tab as Python mirrors it. */
struct ScenesDrawerCard {
  std::string scene_uid;
  std::string scene_name;
  std::string session_id;
  ScenesDrawerTabStatus status = ScenesDrawerTabStatus::Idle;
  int workers_done = 0;
  int workers_total = 0;
  bool is_active = false;
  bool attention = false;
};

/** The rail's last layout, stored on the region's `regiondata`. Rects are
 * WINDOW pixels, laid out by the draw pass only. */
struct ScenesDrawerRuntime {
  std::vector<ScenesDrawerCard> cards;
  /** One hit rect per card (empty when scrolled out) and its x (delete)
   * control (empty when not shown); the "+" tab. */
  std::vector<rcti> rail_rects;
  std::vector<rcti> rail_close_rects;
  rcti rail_new_rect = {};
  /** Hovered item (#VIEW3D_SCENES_RAIL_HIT_NEW, a card index or none). */
  int rail_hover = -1;
  bool rail_hover_close = false;
  /** The tabs reach the View3D tools (their buttons' rows): the area layout
   * then places the tools right of the rail (`area.cc`). Set by the draw. */
  bool rail_push_tools = false;
  /** `rail_push_tools` changed in the last draw: the region listener re-lays
   * the area out (a draw pass cannot; its tags are wiped). */
  bool rail_layout_pending = false;
  /** The tools had no buttons to measure when the rail drew (a screen shown
   * for the first time draws the rail before them, e.g. after a workspace
   * switch): redraws still allowed to decide `rail_push_tools` again. */
  int rail_push_retries = 3;
  /** Session uid of the active tab last scrolled into view. */
  std::string rail_revealed_uid;
  /** Scroll of the tabs above the pinned "+" when they do not fit. */
  float rail_scroll = 0.0f;
  float rail_scroll_max = 0.0f;
};

/* The rail is this wide (unscaled UI units); its tabs are the Moodboard tab's
 * width. */
#define VIEW3D_SCENES_RAIL_WIDTH 30
#define VIEW3D_SCENES_RAIL_TAB_W 22.0f
#define VIEW3D_SCENES_RAIL_HIT_NONE -1
#define VIEW3D_SCENES_RAIL_HIT_NEW -2

/**
 * True when `area` is the window's main 3D View and so shows the rail: the
 * region's poll (`drawer_region_poll`, the window's largest View3D, in any
 * workspace) passed on the last refresh. Every other View3D keeps a
 * poll-failed rail region, so a split layout shows one rail.
 */
inline bool view3d_scenes_drawer_area_hosts(const ScrArea *area)
{
  if (area == nullptr || area->spacetype != SPACE_VIEW3D) {
    return false;
  }
  for (const ARegion &region : area->regionbase) {
    if (region.regiontype == VIEW3D_SCENES_DRAWER_REGION_TYPE) {
      return (region.flag & RGN_FLAG_POLL_FAILED) == 0;
    }
  }
  return false;
}

/** True on a tab or "+" of the rail (window pixels). The rail floats over the
 * viewport, so the strip between and below the tabs is the viewport's. */
inline bool view3d_scenes_rail_contains_xy(const ARegion *region, const int xy[2])
{
  const ScenesDrawerRuntime *runtime = region ? static_cast<const ScenesDrawerRuntime *>(
                                                    region->regiondata) :
                                                nullptr;
  if (runtime == nullptr) {
    return false;
  }
  if (BLI_rcti_isect_pt_v(&runtime->rail_new_rect, xy)) {
    return true;
  }
  for (const rcti &rect : runtime->rail_rects) {
    if (BLI_rcti_size_y(&rect) > 0 && BLI_rcti_isect_pt_v(&rect, xy)) {
      return true;
    }
  }
  return false;
}

/** The rail's own pixels on a hosting View3D: its tabs and "+". */
inline bool view3d_scenes_drawer_contains_xy(const ScrArea *area,
                                             const ARegion *region,
                                             const int xy[2])
{
  return area != nullptr && region != nullptr && area->spacetype == SPACE_VIEW3D &&
         region->regiontype == VIEW3D_SCENES_DRAWER_REGION_TYPE &&
         !(region->flag & (RGN_FLAG_HIDDEN | RGN_FLAG_POLL_FAILED)) &&
         view3d_scenes_rail_contains_xy(region, xy);
}

}  // namespace blender
