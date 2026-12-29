/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spview3d
 *
 * Scene tab rail: the region (which View3D hosts it, its lifecycle), the
 * click / hover / scroll operators and their keymap. Painting and what a
 * click does live in `view3d_scenes_rail.cc`.
 */

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_rect.hh"

#include "BKE_context.hh"
#include "BKE_screen.hh"

#include "DNA_screen_types.h"
#include "DNA_space_types.h"
#include "DNA_userdef_types.h"
#include "DNA_windowmanager_types.h"

#include "ED_screen.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"

#include "UI_interface.hh"

#include "WM_api.hh"
#include "WM_keymap.hh"
#include "WM_types.hh"

#include "view3d_scenes_drawer.hh"

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Region
 * \{ */

static ScenesDrawerRuntime *rail_runtime(ARegion *region)
{
  if (region == nullptr) {
    return nullptr;
  }
  if (region->regiondata == nullptr) {
    region->regiondata = MEM_new<ScenesDrawerRuntime>("scenes rail runtime");
  }
  return static_cast<ScenesDrawerRuntime *>(region->regiondata);
}

/* The rail's host in `screen`: its largest 3D View, the first of equals.
 * Zen has one; an Engine workspace may split several (Animation's camera
 * view, Scripting's small one) and only the main one shows the rail. Sizes
 * come from the area vertices, which are current before any area's `totrct`
 * is (polls run inside `ED_area_init`, area by area). */
static bool rail_area_is_main_view3d(const bScreen *screen, const ScrArea *area)
{
  if (screen == nullptr || area == nullptr || area->spacetype != SPACE_VIEW3D) {
    return false;
  }
  const ScrArea *main = nullptr;
  int main_size = -1;
  for (const ScrArea &other : screen->areabase) {
    if (other.spacetype != SPACE_VIEW3D || other.v1 == nullptr || other.v3 == nullptr) {
      continue;
    }
    const int size = (int(other.v3->vec.x) - int(other.v1->vec.x)) *
                     (int(other.v3->vec.y) - int(other.v1->vec.y));
    if (size > main_size) {
      main = &other;
      main_size = size;
    }
  }
  return main == area;
}

/* The region poll's answer without a context: SpaceType.init gets only
 * (wm, area), so find the window whose active screen holds `area`. */
static bool rail_area_hosts_in_wm(wmWindowManager *wm, const ScrArea *area)
{
  if (wm == nullptr || area == nullptr) {
    return false;
  }
  for (wmWindow &win : wm->windows) {
    const bScreen *screen = WM_window_get_active_screen(&win);
    if (screen == nullptr || BLI_findindex(&screen->areabase, area) == -1) {
      continue;
    }
    return rail_area_is_main_view3d(screen, area);
  }
  return false;
}

ARegion *view3d_scenes_drawer_region_find(const ScrArea *area)
{
  if (area == nullptr || area->spacetype != SPACE_VIEW3D) {
    return nullptr;
  }
  return BKE_area_find_region_type(const_cast<ScrArea *>(area),
                                   VIEW3D_SCENES_DRAWER_REGION_TYPE);
}

/* A fixed-width strip, never hidden: the layout floats it over the viewport
 * (`area.cc`). */
static void rail_size_sync(ScrArea *area, ARegion *region)
{
  bool changed = false;
  if (region->flag & RGN_FLAG_HIDDEN) {
    region->flag &= ~RGN_FLAG_HIDDEN;
    changed = true;
  }
  if (region->sizex != VIEW3D_SCENES_RAIL_WIDTH) {
    region->sizex = VIEW3D_SCENES_RAIL_WIDTH;
    changed = true;
  }
  if (changed && area != nullptr) {
    ED_area_tag_region_size_update(area, region);
  }
}

static void rail_region_listener(const wmRegionListenerParams *params)
{
  /* Tag here: `wm_draw.cc` wipes a redraw tagged from inside the draw pass. */
  view3d_scenes_rail_listener(params);
  const wmNotifier *notifier = params->notifier;
  /* Scene switches, chat state and the Python tab mirror all arrive as
   * scene / window-manager notifications; a repaint is one cheap RNA walk. */
  if (ELEM(notifier->category, NC_SCENE, NC_WM, NC_WINDOW, NC_SCREEN) ||
      (notifier->category == NC_SPACE &&
       ELEM(notifier->data, ND_SPACE_MIXIE, ND_SPACE_SCENES_DRAWER)))
  {
    ED_region_tag_redraw(params->region);
  }
}

static bool rail_region_poll(const RegionPollParams *params)
{
  /* Polls run on every screen refresh check, so resizing a split layout
   * moves the rail to the viewport that became the main one. One pass over
   * the screen's areas, nothing else. */
  return rail_area_is_main_view3d(params->screen, params->area);
}

static void rail_region_init(wmWindowManager *wm, ARegion *region)
{
  rail_runtime(region);
  wmKeyMap *keymap = WM_keymap_ensure(
      wm->runtime->defaultconf, "Scenes Drawer Grip", SPACE_VIEW3D, VIEW3D_SCENES_DRAWER_REGION_TYPE);
  WM_event_add_keymap_handler_priority(&region->runtime->handlers, keymap, 0);
  ED_region_tag_redraw(region);
}

static void rail_region_free(ARegion *region)
{
  if (region->regiondata != nullptr) {
    MEM_delete(static_cast<ScenesDrawerRuntime *>(region->regiondata));
    region->regiondata = nullptr;
  }
}

static void rail_region_exit(wmWindowManager * /*wm*/, ARegion *region)
{
  rail_region_free(region);
}

void view3d_scenes_drawer_region_register(SpaceType *st)
{
  ARegionType *art = MEM_new_zeroed<ARegionType>("spacetype view3d scenes rail region");
  art->regionid = VIEW3D_SCENES_DRAWER_REGION_TYPE;
  art->prefsizex = VIEW3D_SCENES_RAIL_WIDTH;
  art->keymapflag = 0;
  art->poll = rail_region_poll;
  art->listener = rail_region_listener;
  art->init = rail_region_init;
  art->draw = view3d_scenes_drawer_region_draw;
  art->exit = rail_region_exit;
  art->free = rail_region_free;
  BLI_addhead(&st->regiontypes, art);
}

/** The first non-header region of the area: the rail goes right before it,
 * after every header, so floating regions placed later (the tools) are laid
 * out after the rail. */
static ARegion *rail_region_anchor(ScrArea *area)
{
  for (ARegion &region : area->regionbase) {
    if (region.regiontype == VIEW3D_SCENES_DRAWER_REGION_TYPE) {
      continue;
    }
    if (!ELEM(region.regiontype, RGN_TYPE_HEADER, RGN_TYPE_TOOL_HEADER, RGN_TYPE_FOOTER)) {
      return &region;
    }
  }
  return nullptr;
}

void view3d_scenes_drawer_region_ensure(wmWindowManager *wm, ScrArea *area)
{
  if (!area || area->spacetype != SPACE_VIEW3D) {
    return;
  }
  ARegion *anchor = rail_region_anchor(area);
  if (ARegion *existing = BKE_area_find_region_type(area, VIEW3D_SCENES_DRAWER_REGION_TYPE)) {
    if (anchor && existing->next != anchor) {
      BLI_remlink(&area->regionbase, existing);
      BLI_insertlinkbefore(&area->regionbase, anchor, existing);
    }
    rail_size_sync(area, existing);
    return;
  }

  ARegion *region = BKE_area_region_new();
  if (anchor) {
    BLI_insertlinkbefore(&area->regionbase, anchor, region);
  }
  else {
    BLI_addtail(&area->regionbase, region);
  }
  region->regiontype = VIEW3D_SCENES_DRAWER_REGION_TYPE;
  region->alignment = RGN_ALIGN_LEFT;
  region->flag |= RGN_FLAG_TEMP_REGIONDATA | RGN_FLAG_POLL_FAILED | RGN_FLAG_NO_USER_RESIZE;
  region->runtime->type = BKE_regiontype_from_id(area->type, region->regiontype);
  /* Poll and size the region here so the very first refresh lays it out. */
  if (rail_area_hosts_in_wm(wm, area)) {
    region->flag &= ~RGN_FLAG_POLL_FAILED;
  }
  rail_size_sync(area, region);
  area->flag |= AREA_FLAG_REGION_SIZE_UPDATE;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Operators
 * \{ */

static bool rail_op_poll(bContext *C)
{
  ARegion *region = CTX_wm_region(C);
  return region != nullptr && region->regiontype == VIEW3D_SCENES_DRAWER_REGION_TYPE &&
         view3d_scenes_drawer_area_hosts(CTX_wm_area(C));
}

static ScenesDrawerRuntime *context_runtime(bContext *C)
{
  return static_cast<ScenesDrawerRuntime *>(CTX_wm_region(C)->regiondata);
}

static wmOperatorStatus rail_click_invoke(bContext *C, wmOperator * /*op*/, const wmEvent *event)
{
  ScenesDrawerRuntime *runtime = context_runtime(C);
  if (runtime == nullptr) {
    return OPERATOR_PASS_THROUGH;
  }
  return view3d_scenes_rail_click(C, CTX_wm_region(C), runtime, event);
}

static void VIEW3D_OT_scenes_drawer_click(wmOperatorType *ot)
{
  ot->name = "Scene Tab Click";
  ot->idname = "VIEW3D_OT_scenes_drawer_click";
  ot->description = "Switch to, add, delete or rename a scene tab";
  ot->invoke = rail_click_invoke;
  ot->poll = rail_op_poll;
  ot->flag = OPTYPE_INTERNAL;
}

static wmOperatorStatus rail_hover_invoke(bContext *C, wmOperator * /*op*/, const wmEvent *event)
{
  ScenesDrawerRuntime *runtime = context_runtime(C);
  if (runtime == nullptr) {
    return OPERATOR_PASS_THROUGH;
  }
  const int hit = view3d_scenes_rail_hit(runtime, event->xy);
  const bool close = view3d_scenes_rail_close_hit(runtime, event->xy) >= 0;
  if (hit != runtime->rail_hover || close != runtime->rail_hover_close) {
    runtime->rail_hover = hit;
    runtime->rail_hover_close = close;
    ED_region_tag_redraw(CTX_wm_region(C));
  }
  return OPERATOR_PASS_THROUGH;
}

static void VIEW3D_OT_scenes_drawer_hover(wmOperatorType *ot)
{
  ot->name = "Scene Tab Hover";
  ot->idname = "VIEW3D_OT_scenes_drawer_hover";
  ot->description = "Track the pointer over the scene tabs";
  ot->invoke = rail_hover_invoke;
  ot->poll = rail_op_poll;
  ot->flag = OPTYPE_INTERNAL;
}

static wmOperatorStatus rail_scroll_exec(bContext *C, wmOperator *op)
{
  ScenesDrawerRuntime *runtime = context_runtime(C);
  if (runtime == nullptr) {
    return OPERATOR_PASS_THROUGH;
  }
  return view3d_scenes_rail_scroll(
      CTX_wm_region(C), runtime, float(RNA_int_get(op->ptr, "delta")) * 40.0f * UI_SCALE_FAC);
}

static wmOperatorStatus rail_scroll_invoke(bContext *C, wmOperator *op, const wmEvent *event)
{
  if (event->type != MOUSEPAN) {
    return rail_scroll_exec(C, op);
  }
  ScenesDrawerRuntime *runtime = context_runtime(C);
  if (runtime == nullptr) {
    return OPERATOR_PASS_THROUGH;
  }
  /* Trackpad: pixel for pixel. `WM_event_absolute_delta_y` already honours
   * the natural-scrolling preference. */
  return view3d_scenes_rail_scroll(
      CTX_wm_region(C), runtime, float(WM_event_absolute_delta_y(event)));
}

static void VIEW3D_OT_scenes_drawer_scroll(wmOperatorType *ot)
{
  ot->name = "Scroll Scene Tabs";
  ot->idname = "VIEW3D_OT_scenes_drawer_scroll";
  ot->description = "Scroll the scene tabs";
  ot->invoke = rail_scroll_invoke;
  ot->exec = rail_scroll_exec;
  ot->poll = rail_op_poll;
  ot->flag = OPTYPE_INTERNAL;
  RNA_def_int(ot->srna, "delta", 1, -100, 100, "Delta", "Wheel notches, positive scrolls down", -10, 10);
}

void view3d_scenes_drawer_operatortypes()
{
  WM_operatortype_append(VIEW3D_OT_scenes_drawer_click);
  WM_operatortype_append(VIEW3D_OT_scenes_drawer_hover);
  WM_operatortype_append(VIEW3D_OT_scenes_drawer_scroll);
}

/* Mirrored in the addon keyconfig (`space_mixie_chat/ui/scene_tabs_keymap.py`):
 * a keyconfig preset reload wipes C-registered items. */
void view3d_scenes_drawer_keymap(wmKeyConfig *keyconf)
{
  wmKeyMap *keymap = WM_keymap_ensure(
      keyconf, "Scenes Drawer Grip", SPACE_VIEW3D, VIEW3D_SCENES_DRAWER_REGION_TYPE);

  KeyMapItem_Params press{};
  press.type = LEFTMOUSE;
  press.value = KM_PRESS;
  press.modifier = KM_ANY;
  WM_keymap_add_item(keymap, "VIEW3D_OT_scenes_drawer_click", &press);
  press.value = KM_DBL_CLICK;
  WM_keymap_add_item(keymap, "VIEW3D_OT_scenes_drawer_click", &press);
  KeyMapItem_Params move{};
  move.type = MOUSEMOVE;
  move.value = KM_ANY;
  WM_keymap_add_item(keymap, "VIEW3D_OT_scenes_drawer_hover", &move);
  /* Wheel notches and the trackpad pan scroll the tabs; the operator passes
   * the event through when nothing overflows. */
  KeyMapItem_Params wheel_down{};
  wheel_down.type = WHEELDOWNMOUSE;
  wheel_down.value = KM_PRESS;
  wmKeyMapItem *kmi = WM_keymap_add_item(keymap, "VIEW3D_OT_scenes_drawer_scroll", &wheel_down);
  RNA_int_set(kmi->ptr, "delta", 1);
  KeyMapItem_Params wheel_up{};
  wheel_up.type = WHEELUPMOUSE;
  wheel_up.value = KM_PRESS;
  kmi = WM_keymap_add_item(keymap, "VIEW3D_OT_scenes_drawer_scroll", &wheel_up);
  RNA_int_set(kmi->ptr, "delta", -1);
  KeyMapItem_Params pan{};
  pan.type = MOUSEPAN;
  pan.value = KM_ANY;
  WM_keymap_add_item(keymap, "VIEW3D_OT_scenes_drawer_scroll", &pan);
}

/** \} */

}  // namespace blender
