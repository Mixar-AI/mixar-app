/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spview3d
 *
 * Scene tab rail: one vertical tab per scene tab (one Blender Scene + one
 * agent chat each) and a green "+" below them, floating over the left edge of
 * the window's main 3D View — its largest, in Zen and Engine workspaces alike
 * — like the moodboard tab on the right edge. A click switches scene, "+"
 * adds one, a tab's x deletes it after a Yes/No confirmation and a
 * double-click renames it.
 *
 * What it paints comes from Python (`wm.mixar_scene_tabs`, refreshed by
 * `space_mixie_chat/ui/properties/scene_tabs_props.py`); what a click does is
 * a Python operator (`mixie_chat.new_scene_tab` / `switch_scene_tab` /
 * `rename_scene_tab` / `delete_scene_tabs`). C owns pixels and hit geometry.
 *
 * Region lifecycle, operators and keymap: `view3d_scenes_drawer.cc`;
 * painting and click behaviour: `view3d_scenes_rail.cc`; QA targets:
 * `view3d_scenes_drawer_qa.cc`.
 */

#pragma once

#include "BKE_context.hh"
#include "BKE_screen.hh"

#include "DNA_screen_types.h"
#include "DNA_space_types.h"
#include "DNA_windowmanager_types.h"

#include "ED_scenes_drawer.hh"

#include "WM_api.hh"
#include "WM_types.hh"

struct ARegion;
struct ScrArea;
struct SpaceType;
struct bContext;
struct wmEvent;
struct wmKeyConfig;
struct wmRegionListenerParams;
struct wmWindowManager;

namespace blender {

ARegion *view3d_scenes_drawer_region_find(const ScrArea *area);

/** The area of `screen` that hosts the rail (`view3d_scenes_drawer_area_hosts`). */
inline ScrArea *view3d_scenes_drawer_screen_host(const bScreen *screen)
{
  if (screen == nullptr) {
    return nullptr;
  }
  for (ScrArea &area : screen->areabase) {
    if (view3d_scenes_drawer_area_hosts(&area)) {
      return &area;
    }
  }
  return nullptr;
}

void view3d_scenes_drawer_region_draw(const bContext *C, ARegion *region);
void view3d_scenes_drawer_region_register(SpaceType *st);
/** Add the rail region to a View3D area that predates it. */
void view3d_scenes_drawer_region_ensure(wmWindowManager *wm, ScrArea *area);

/** `view3d.scenes_drawer_{click,hover,scroll}`. */
void view3d_scenes_drawer_operatortypes();
void view3d_scenes_drawer_keymap(wmKeyConfig *keyconf);
void view3d_scenes_drawer_qa_targets_register();

/* The rail (`view3d_scenes_rail.cc`). */

/** Pull the tab list Python keeps on the WindowManager into the runtime. */
void view3d_scenes_rail_sync_cards(const bContext *C, ScenesDrawerRuntime *runtime);
/** One folder tab: base on the left of `tab`, both ends slanted in by `slant`, filled from
 * `fill_edge` (base) to `fill_view`. */
void view3d_scenes_rail_draw_tab(const rctf &tab,
                                 float slant,
                                 const float fill_edge[4],
                                 const float fill_view[4],
                                 const float border[4]);
/** #VIEW3D_SCENES_RAIL_HIT_NEW, a card index, or #VIEW3D_SCENES_RAIL_HIT_NONE. */
int view3d_scenes_rail_hit(const ScenesDrawerRuntime *runtime, const int xy[2]);
/** Index of the card whose x (delete) control is at `xy`, or -1. */
int view3d_scenes_rail_close_hit(const ScenesDrawerRuntime *runtime, const int xy[2]);
/** A press (or double-click) on the rail; passes through off its tabs. */
wmOperatorStatus view3d_scenes_rail_click(bContext *C, ARegion *region,
                                          ScenesDrawerRuntime *runtime, const wmEvent *event);
/** Wheel / trackpad over the rail; passes through when nothing overflows. */
wmOperatorStatus view3d_scenes_rail_scroll(ARegion *region, ScenesDrawerRuntime *runtime,
                                           float delta);
/** Applies a tools push/release the rail's last draw decided (region listener). */
void view3d_scenes_rail_listener(const wmRegionListenerParams *params);

}  // namespace blender
