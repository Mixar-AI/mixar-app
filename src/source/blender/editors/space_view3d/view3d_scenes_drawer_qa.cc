/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** QA targets for the scene tab rail: "+" (`scenes_rail_new`), each tab's
 * label part (`scenes_rail_tab`, `sel` on the active scene's) and its x
 * (`scenes_rail_close`), as the last draw pass laid them out. */
#include <algorithm>
#include "DNA_windowmanager_types.h"
#include "WM_api.hh"
#include "../interface/interface_qa_inspect.hh"
#include "view3d_scenes_drawer.hh"

namespace blender {

namespace {

void rail_qa_targets(const wmWindow * /*win*/,
                     const ScrArea *area,
                     const ARegion *region,
                     std::vector<MixarQATarget> &r_targets)
{
  /* A View3D that is not the window's main one keeps a poll-failed rail. */
  if (area->spacetype != SPACE_VIEW3D || region->regiontype != VIEW3D_SCENES_DRAWER_REGION_TYPE ||
      (region->flag & RGN_FLAG_POLL_FAILED))
  {
    return;
  }
  const ScenesDrawerRuntime *runtime = static_cast<const ScenesDrawerRuntime *>(region->regiondata);
  if (runtime == nullptr) {
    return;
  }
  auto push = [&](const rcti &rect_win,
                  const char *surface,
                  const std::string &text,
                  const std::string &value,
                  const int index,
                  const bool sel = false) {
    MixarQATarget t;
    t.rect_win = rect_win;
    t.surface = surface;
    t.text = text;
    t.value = value;
    t.index = index;
    t.sel = sel;
    r_targets.push_back(std::move(t));
  };
  if (BLI_rcti_size_x(&runtime->rail_new_rect) > 0) {
    push(runtime->rail_new_rect, "scenes_rail_new", "New scene", "new_scene_tab", -1);
  }
  const int count = std::min(int(runtime->rail_rects.size()), int(runtime->cards.size()));
  for (int i = 0; i < count; i++) {
    const ScenesDrawerCard &card = runtime->cards[i];
    const bool has_close = i < int(runtime->rail_close_rects.size()) &&
                           BLI_rcti_size_y(&runtime->rail_close_rects[i]) > 0;
    /* The tab's target is its label part: a click at its centre must switch,
     * never land on the x at the tab's top. A tab scrolled so far that only
     * its x shows has no tab target. */
    rcti label = runtime->rail_rects[i];
    if (has_close) {
      label.ymax = std::min(label.ymax, runtime->rail_close_rects[i].ymin - 1);
    }
    if (BLI_rcti_size_y(&label) > 0) {
      push(label, "scenes_rail_tab", card.scene_name, card.session_id, i, card.is_active);
    }
    if (has_close) {
      push(runtime->rail_close_rects[i], "scenes_rail_close", card.scene_name, card.scene_uid, i);
    }
  }
}

}  // namespace

void view3d_scenes_drawer_qa_targets_register()
{
  Mixar_qa_register_target_provider(SPACE_VIEW3D, rail_qa_targets);
}

}  // namespace blender
