/* SPDX-FileCopyrightText: 2025 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

#pragma once

#include "MEM_guardedalloc.h"
#include "BLI_listbase.hh"
#include "BKE_screen.hh"
#include "DNA_space_types.h"
#include "DNA_userdef_types.h"
#include "ED_screen.hh"
#include "UI_view2d.hh"
#include "WM_api.hh"
#include "WM_types.hh"

#include "mixie_intern.hh"

namespace blender::ed::mixie {

inline SpaceLink *mixie_create(const ScrArea * /*area*/, const Scene * /*scene*/)
{
  ARegion *region;
  SpaceMixie *smixie;

  smixie = MEM_new<SpaceMixie>("initmixie");
  smixie->spacetype = SPACE_MIXIE;

  /* header */
  region = BKE_area_region_new();
  BLI_addtail(&smixie->regionbase, region);
  region->regiontype = RGN_TYPE_HEADER;
  region->alignment = (U.uiflag & USER_HEADER_BOTTOM) ? RGN_ALIGN_BOTTOM : RGN_ALIGN_TOP;

  /* footer (dock strip) */
  region = BKE_area_region_new();
  BLI_addtail(&smixie->regionbase, region);
  region->regiontype = RGN_TYPE_FOOTER;
  region->alignment = RGN_ALIGN_BOTTOM;

  /* tools region (T-panel toolbar on left side) */
  region = BKE_area_region_new();
  BLI_addtail(&smixie->regionbase, region);
  region->regiontype = RGN_TYPE_TOOLS;
  region->alignment = RGN_ALIGN_LEFT;

  /* Retired sidebar kept for saved-space compatibility; its region poll is always false. */
  region = BKE_area_region_new();
  BLI_addtail(&smixie->regionbase, region);
  region->regiontype = RGN_TYPE_UI;
  region->alignment = RGN_ALIGN_RIGHT;

  /* main region (for image grid and moodboard canvas) */
  region = BKE_area_region_new();
  BLI_addtail(&smixie->regionbase, region);
  region->regiontype = RGN_TYPE_WINDOW;

  /* Initialize View2D for moodboard mode - centered on origin where images are placed.
   * Note: These are initial values; mixie_main_region_init will set the final values
   * but will preserve cur position on subsequent resize operations. */
  region->v2d.tot.xmin = -10000.0f;
  region->v2d.tot.ymin = -10000.0f;
  region->v2d.tot.xmax = 10000.0f;
  region->v2d.tot.ymax = 10000.0f;

  /* Start with a reasonable zoom centered on origin */
  region->v2d.cur.xmin = -500.0f;
  region->v2d.cur.ymin = -500.0f;
  region->v2d.cur.xmax = 500.0f;
  region->v2d.cur.ymax = 500.0f;

  region->v2d.min[0] = 1.0f;
  region->v2d.min[1] = 1.0f;

  region->v2d.max[0] = 32000.0f;
  region->v2d.max[1] = 32000.0f;

  region->v2d.minzoom = 0.05f;
  region->v2d.maxzoom = 21.0f;

  region->v2d.scroll = (V2D_SCROLL_RIGHT | V2D_SCROLL_BOTTOM);
  region->v2d.keepzoom = V2D_LIMITZOOM;
  region->v2d.keeptot = V2D_KEEPTOT_FREE;

  return (SpaceLink *)smixie;
}

inline void mixie_free(SpaceLink * /*sl*/)
{
  mixie_moodboard_free_texture_cache();
}

inline void mixie_init(wmWindowManager * /*wm*/, ScrArea * /*area*/)
{
}

inline SpaceLink *mixie_duplicate(SpaceLink *sl)
{
  SpaceMixie *smixien = static_cast<SpaceMixie *>(MEM_dupalloc_void(sl));
  return (SpaceLink *)smixien;
}

inline void mixie_header_listener(const wmRegionListenerParams *params)
{
  ARegion *region = params->region;
  const wmNotifier *wmn = params->notifier;

  switch (wmn->category) {
    case NC_SCREEN:
      if (ELEM(wmn->data, ND_LAYER, ND_ANIMPLAY)) {
        ED_region_tag_redraw(region);
      }
      break;
    case NC_SPACE:
      if (wmn->data == ND_SPACE_MIXIE) {
        ED_region_tag_redraw(region);
      }
      break;
  }
}

inline void mixie_tools_region_init(wmWindowManager *wm, ARegion *region)
{
  wmKeyMap *keymap;

  ED_region_panels_init(wm, region);

  keymap = WM_keymap_ensure(wm->runtime->defaultconf, "Mixie", SPACE_MIXIE, RGN_TYPE_WINDOW);
  WM_event_add_keymap_handler(&region->runtime->handlers, keymap);
}

inline void mixie_tools_region_draw(const bContext *C, ARegion *region)
{
  ED_region_panels(C, region);
}

inline void mixie_panel_region_listener(const wmRegionListenerParams *params)
{
  ARegion *region = params->region;
  const wmNotifier *wmn = params->notifier;

  switch (wmn->category) {
    case NC_SPACE:
      if (wmn->data == ND_SPACE_MIXIE) {
        ED_region_tag_redraw(region);
      }
      break;
    case NC_SCENE:
      ED_region_tag_redraw(region);
      break;
  }
}

inline void mixie_footer_region_init(wmWindowManager *wm, ARegion *region)
{
  wmKeyMap *keymap;
  ED_region_header_init(region);

  keymap = WM_keymap_ensure(wm->runtime->defaultconf, "Mixie", SPACE_MIXIE, RGN_TYPE_WINDOW);
  WM_event_add_keymap_handler(&region->runtime->handlers, keymap);
}

inline void mixie_footer_region_draw(const bContext *C, ARegion *region)
{
  ED_region_header(C, region);
}

}  // namespace blender::ed::mixie
