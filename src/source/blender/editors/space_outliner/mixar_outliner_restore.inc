/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* A hide operator changes base flags. A value restore keeps all owners,
 * bases and tree inputs in place. Other redraws must retain priority. */
static bool mixar_value_redraw(SpaceOutliner &space, ARegion &region, const Scene *scene)
{
  auto *idx = space.runtime ? space.runtime->index.get() : nullptr;
  if (!idx || !scene || idx->scene != scene->id.session_uid || !idx->layout ||
      space.outlinevis != SO_VIEW_LAYER || space.filter_state != SO_FILTER_OB_ALL ||
      !(space.filter & SO_FILTER_NO_VIEW_LAYERS) || (space.filter & SO_FILTER_NO_COLLECTION) ||
      space.search_string[0] || (space.storeflag & (SO_TREESTORE_REBUILD | SO_TREESTORE_CLEANUP)) ||
      (region.runtime->do_draw & ~RGN_DRAW_NO_REBUILD))
  {
    return outliner_stats::decline("value_context");
  }
  const char *policy = std::getenv("MIXAR_OUTLINER_RETAIN");
  if (policy && STREQ(policy, "0")) {
    return outliner_stats::decline("value_disabled");
  }
  idx->value_redraw = true;
  ED_region_tag_redraw_no_rebuild(&region);
  return true;
}
