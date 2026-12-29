/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

static void finish_tree(Main *mainvar, Scene *scene, ViewLayer *view_layer, SpaceOutliner *space_outliner)
{
  bool stable = true;
  {
    Mixar_StallScope scope("outliner", "sort");

    switch (space_outliner->sort_method) {
      case SO_SORT_ALPHA:
        outliner_sort(&space_outliner->runtime->tree);
        break;

      case SO_SORT_CUSTOM:
        stable = outliner_sort_custom(mainvar, scene, &space_outliner->runtime->tree);
        break;

      case SO_SORT_NONE:
        break;

      default:
        BLI_assert_unreachable();
        break;
    }
  }
  outliner_filter_tree(*mainvar, space_outliner, scene, view_layer);
  /* Other layers can supply independent directdata bases for the same UID. */
  if (space_outliner->outlinevis == SO_VIEW_LAYER &&
      (space_outliner->filter & SO_FILTER_NO_VIEW_LAYERS) && !space_outliner->search_string[0] &&
      !outliner_requires_rebuild_on_select_or_active_change(space_outliner))
  {
    Mixar_StallScope scope("outliner", "index");
    auto &index = space_outliner->runtime->index;
    index = std::make_unique<MixarTree>();
    mixar_index_objects(*index, space_outliner->runtime->tree);
    index->scene = scene->id.session_uid;
    index->layer = view_layer;
    index->sort_stable = stable;
  }
}
