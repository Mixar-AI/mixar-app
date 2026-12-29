/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spview3d
 *
 * Scene tab rail input: hit tests on the rects the draw pass laid out, what a
 * click does ("+" adds a scene, a tab switches to it, its x asks to delete it,
 * a double-click renames it), scrolling, and the listener that applies a
 * tools push the draw decided.
 */

#include <algorithm>
#include <string>

#include "BLI_rect.hh"

#include "BKE_context.hh"
#include "BKE_screen.hh"

#include "DNA_screen_types.h"

#include "ED_screen.hh"

#include "RNA_access.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "view3d_scenes_drawer.hh"

namespace blender {

/** Run a `mixie_chat.*` scene-tab operator (the tabs are Python's). */
static void rail_call(bContext *C,
                      const char *idname,
                      const wm::OpCallContext context,
                      const char *property,
                      const std::string &value,
                      const wmEvent *event)
{
  wmOperatorType *ot = WM_operatortype_find(idname, true);
  if (ot == nullptr) {
    return;
  }
  PointerRNA props = WM_operator_properties_create_ptr(ot);
  if (property != nullptr && RNA_struct_find_property(&props, property) != nullptr) {
    RNA_string_set(&props, property, value.c_str());
  }
  WM_operator_name_call_ptr(C, ot, context, &props, event);
  WM_operator_properties_free(&props);
}

void view3d_scenes_rail_listener(const wmRegionListenerParams *params)
{
  ScenesDrawerRuntime *runtime = static_cast<ScenesDrawerRuntime *>(params->region->regiondata);
  if (runtime == nullptr || !runtime->rail_layout_pending) {
    return;
  }
  runtime->rail_layout_pending = false;
  if (ARegion *tools = BKE_area_find_region_type(params->area, RGN_TYPE_TOOLS)) {
    ED_area_tag_region_size_update(params->area, tools);
    ED_region_tag_redraw(tools);
  }
  ED_region_tag_redraw(params->region);
}

int view3d_scenes_rail_close_hit(const ScenesDrawerRuntime *runtime, const int xy[2])
{
  if (runtime == nullptr) {
    return -1;
  }
  const int count = std::min(int(runtime->rail_close_rects.size()), int(runtime->cards.size()));
  for (int i = 0; i < count; i++) {
    const rcti &rect = runtime->rail_close_rects[i];
    if (BLI_rcti_size_y(&rect) > 0 && BLI_rcti_isect_pt_v(&rect, xy)) {
      return i;
    }
  }
  return -1;
}

int view3d_scenes_rail_hit(const ScenesDrawerRuntime *runtime, const int xy[2])
{
  if (runtime == nullptr) {
    return VIEW3D_SCENES_RAIL_HIT_NONE;
  }
  if (BLI_rcti_isect_pt_v(&runtime->rail_new_rect, xy)) {
    return VIEW3D_SCENES_RAIL_HIT_NEW;
  }
  const int count = std::min(int(runtime->rail_rects.size()), int(runtime->cards.size()));
  for (int i = 0; i < count; i++) {
    const rcti &rect = runtime->rail_rects[i];
    if (BLI_rcti_size_y(&rect) > 0 && BLI_rcti_isect_pt_v(&rect, xy)) {
      return i;
    }
  }
  return VIEW3D_SCENES_RAIL_HIT_NONE;
}

/** "+" adds a scene, a tab switches to its scene, its x asks to delete it
 * (`mixie_chat.delete_scene_tabs`' Yes/No confirmation, No by default) and a
 * double-click renames it (`mixie_chat.rename_scene_tab`'s name dialog). */
wmOperatorStatus view3d_scenes_rail_click(bContext *C,
                                          ARegion *region,
                                          ScenesDrawerRuntime *runtime,
                                          const wmEvent *event)
{
  const int close = view3d_scenes_rail_close_hit(runtime, event->xy);
  const int hit = view3d_scenes_rail_hit(runtime, event->xy);
  if (hit == VIEW3D_SCENES_RAIL_HIT_NONE) {
    return OPERATOR_PASS_THROUGH;
  }
  if (event->val == KM_DBL_CLICK) {
    if (hit >= 0 && close < 0) {
      rail_call(C, "MIXIE_CHAT_OT_rename_scene_tab", wm::OpCallContext::InvokeDefault,
                "scene_uid", runtime->cards[hit].scene_uid, event);
    }
    return OPERATOR_FINISHED;
  }
  if (close >= 0) {
    rail_call(C, "MIXIE_CHAT_OT_delete_scene_tabs", wm::OpCallContext::InvokeDefault,
              "scene_uids", "[\"" + runtime->cards[close].scene_uid + "\"]", nullptr);
  }
  else if (hit == VIEW3D_SCENES_RAIL_HIT_NEW) {
    rail_call(C, "MIXIE_CHAT_OT_new_scene_tab", wm::OpCallContext::ExecDefault, nullptr, "",
              nullptr);
  }
  else if (!runtime->cards[hit].is_active) {
    rail_call(C, "MIXIE_CHAT_OT_switch_scene_tab", wm::OpCallContext::ExecDefault, "scene_name",
              runtime->cards[hit].scene_name, nullptr);
  }
  WM_event_add_notifier(C, NC_SCENE, nullptr);
  ED_region_tag_redraw(region);
  return OPERATOR_FINISHED;
}

/** Scroll the tabs above the pinned "+"; pixel deltas, window space. */
wmOperatorStatus view3d_scenes_rail_scroll(ARegion *region, ScenesDrawerRuntime *runtime, const float delta)
{
  if (runtime->rail_scroll_max <= 0.0f) {
    return OPERATOR_PASS_THROUGH;
  }
  runtime->rail_scroll = std::clamp(runtime->rail_scroll + delta, 0.0f, runtime->rail_scroll_max);
  ED_region_tag_redraw(region);
  return OPERATOR_FINISHED;
}

}  // namespace blender
