/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

static bool outliner_element_visible_get(const Main &bmain,
                                         const Scene *scene,
                                         ViewLayer *view_layer,
                                         TreeElement *te,
                                         const eSpaceOutliner_Filter exclude_filter)
{
  if ((exclude_filter & SO_FILTER_ANY) == 0) {
    return true;
  }

  TreeStoreElem *tselem = TREESTORE(te);
  if ((tselem->type == TSE_SOME_ID) && (te->idcode == ID_OB)) {
    if ((exclude_filter & SO_FILTER_OB_TYPE) == SO_FILTER_OB_TYPE) {
      return false;
    }

    Object *ob = id_cast<Object *>(tselem->id);
    Base *base = static_cast<Base *>(te->directdata);
    BLI_assert((base == nullptr) || (base->object == ob));

    if (exclude_filter & SO_FILTER_OB_TYPE) {
      switch (ob->type) {
        case OB_MESH:
          if (exclude_filter & SO_FILTER_NO_OB_MESH) {
            return false;
          }
          break;
        case OB_ARMATURE:
          if (exclude_filter & SO_FILTER_NO_OB_ARMATURE) {
            return false;
          }
          break;
        case OB_EMPTY:
          if (exclude_filter & SO_FILTER_NO_OB_EMPTY) {
            return false;
          }
          break;
        case OB_LAMP:
          if (exclude_filter & SO_FILTER_NO_OB_LAMP) {
            return false;
          }
          break;
        case OB_CAMERA:
          if (exclude_filter & SO_FILTER_NO_OB_CAMERA) {
            return false;
          }
          break;
        case OB_GREASE_PENCIL:
          if (exclude_filter & SO_FILTER_NO_OB_GREASE_PENCIL) {
            return false;
          }
          break;
        default:
          if (exclude_filter & SO_FILTER_NO_OB_OTHERS) {
            return false;
          }
          break;
      }
    }

    if (exclude_filter & SO_FILTER_OB_STATE) {
      if (base == nullptr) {
        BKE_view_layer_synced_ensure(bmain, scene, view_layer);
        base = BKE_view_layer_base_find(view_layer, ob);

        if (base == nullptr) {
          return false;
        }
      }

      bool is_visible = true;
      if (exclude_filter & SO_FILTER_OB_STATE_VISIBLE) {
        if ((base->flag & BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT) == 0) {
          is_visible = false;
        }
      }
      else if (exclude_filter & SO_FILTER_OB_STATE_SELECTED) {
        if ((base->flag & BASE_SELECTED) == 0) {
          is_visible = false;
        }
      }
      else if (exclude_filter & SO_FILTER_OB_STATE_SELECTABLE) {
        if ((base->flag & BASE_SELECTABLE) == 0) {
          is_visible = false;
        }
      }
      else {
        BLI_assert(exclude_filter & SO_FILTER_OB_STATE_ACTIVE);
        BKE_view_layer_synced_ensure(bmain, scene, view_layer);
        if (base != BKE_view_layer_active_base_get(view_layer)) {
          is_visible = false;
        }
      }

      if (exclude_filter & SO_FILTER_OB_STATE_INVERSE) {
        is_visible = !is_visible;
      }

      return is_visible;
    }

    if ((te->parent != nullptr) && (TREESTORE(te->parent)->type == TSE_SOME_ID) &&
        (te->parent->idcode == ID_OB))
    {
      if (exclude_filter & SO_FILTER_NO_CHILDREN) {
        return false;
      }
    }
  }
  else if ((te->idcode == ID_MA) && (exclude_filter & SO_FILTER_NO_OB_MATERIAL)) {
    return false;
  }
  else if ((te->idcode == ID_KE) && (exclude_filter & SO_FILTER_NO_OB_SHAPE_KEYS)) {
    return false;
  }
  else if ((TREESTORE(te)->type == TSE_BONE_COLLECTION_BASE) &&
           (exclude_filter & SO_FILTER_NO_ARMATURE_BONE_COLLECTION))
  {
    return false;
  }
  else if ((te->parent != nullptr) && (TREESTORE(te->parent)->type == TSE_SOME_ID) &&
           (te->parent->idcode == ID_OB))
  {
    if (exclude_filter & SO_FILTER_NO_OB_CONTENT) {
      return false;
    }
    const eTreeStoreElemType type = eTreeStoreElemType(TREESTORE(te)->type);
    const Object *parent_ob = id_cast<Object *>(TREESTORE(te->parent)->id);
    if (type == TSE_SOME_ID && (TREESTORE(te)->id == parent_ob->data)) {
      if (exclude_filter & SO_FILTER_NO_OB_DATA) {
        return false;
      }
    }
    else if ((type == TSE_ANIM_DATA) && (exclude_filter & SO_FILTER_NO_OB_ANIMATION)) {
      return false;
    }
    else if ((type == TSE_CONSTRAINT_BASE) && (exclude_filter & SO_FILTER_NO_OB_CONSTRAINTS)) {
      return false;
    }
    else if ((type == TSE_MODIFIER_BASE) && (exclude_filter & SO_FILTER_NO_OB_MODIFIERS)) {
      return false;
    }
    else if ((type == TSE_DEFGROUP_BASE) && (exclude_filter & SO_FILTER_NO_OB_DEFGROUP)) {
      return false;
    }
    else if ((type == TSE_GPENCIL_EFFECT_BASE) &&
             (exclude_filter & SO_FILTER_NO_GREASE_PENCIL_EFFECTS))
    {
      return false;
    }
    else if ((type == TSE_POSE_BASE) && (exclude_filter & SO_FILTER_NO_POSE_BONES)) {
      return false;
    }
  }

  return true;
}

static bool outliner_filter_has_name(TreeElement *te, const char *name, int flags)
{
  /* Use `fnmatch` for shell-style globing.
   * - Case-insensitive (optionally).
   * - Don't handle escape characters as "special" characters are not expected in names.
   *   Unlike shell input - `\` should be treated like any other character.
   */
  int fn_flag = FNM_NOESCAPE;

  if ((flags & SO_FIND_CASE_SENSITIVE) == 0) {
    fn_flag |= FNM_CASEFOLD;
  }

  return fnmatch(name, te->name, fn_flag) == 0;
}

static bool outliner_element_is_collection_or_object(TreeElement *te)
{
  TreeStoreElem *tselem = TREESTORE(te);

  if ((tselem->type == TSE_SOME_ID) && (te->idcode == ID_OB)) {
    return true;
  }

  /* Collection instance datablocks should not be extracted. */
  if (outliner_is_collection_tree_element(te) && !(te->parent && te->parent->idcode == ID_OB)) {
    return true;
  }

  return false;
}

static TreeElement *outliner_extract_children_from_subtree(TreeElement *element,
                                                           ListBaseT<TreeElement> *parent_subtree)
{
  TreeElement *te_next = element->next;

  if (outliner_element_is_collection_or_object(element)) {
    TreeElement *te_prev = nullptr;
    for (TreeElement *te = element->subtree.last(); te; te = te_prev) {
      te_prev = te->prev;

      if (!outliner_element_is_collection_or_object(te)) {
        continue;
      }

      te_next = te;
      BLI_remlink(&element->subtree, te);
      BLI_insertlinkafter(parent_subtree, element->prev, te);
      te->parent = element->parent;
    }
  }

  outliner_free_tree_element(element, parent_subtree);
  return te_next;
}

static int outliner_filter_subtree(SpaceOutliner *space_outliner,
                                   const Main &bmain,
                                   const Scene *scene,
                                   ViewLayer *view_layer,
                                   ListBaseT<TreeElement> *lb,
                                   const char *search_string,
                                   const eSpaceOutliner_Filter exclude_filter)
{
  TreeElement *te, *te_next;
  TreeStoreElem *tselem;

  for (te = lb->first(); te; te = te_next) {
    te_next = te->next;
    if (outliner_element_visible_get(bmain, scene, view_layer, te, exclude_filter) == false) {
      /* Don't free the tree, but extract the children from the parent and add to this tree. */
      /* This also needs filtering the subtree prior (see #69246). */
      outliner_filter_subtree(
          space_outliner, bmain, scene, view_layer, &te->subtree, search_string, exclude_filter);
      te_next = outliner_extract_children_from_subtree(te, lb);
      continue;
    }
    if ((exclude_filter & SO_FILTER_SEARCH) == 0) {
      /* Filter subtree too. */
      outliner_filter_subtree(
          space_outliner, bmain, scene, view_layer, &te->subtree, search_string, exclude_filter);
      continue;
    }

    if (!outliner_filter_has_name(te, search_string, space_outliner->search_flags)) {
      /* item isn't something we're looking for, but...
       * - if the subtree is expanded, check if there are any matches that can be easily found
       *     so that searching for "cu" in the default scene will still match the Cube
       * - otherwise, we can't see within the subtree and the item doesn't match,
       *     so these can be safely ignored (i.e. the subtree can get freed)
       */
      tselem = TREESTORE(te);

      /* flag as not a found item */
      tselem->flag &= ~TSE_SEARCHMATCH;

      if (!TSELEM_OPEN(tselem, space_outliner) || outliner_filter_subtree(space_outliner,
                                                                          bmain,
                                                                          scene,
                                                                          view_layer,
                                                                          &te->subtree,
                                                                          search_string,
                                                                          exclude_filter) == 0)
      {
        outliner_free_tree_element(te, lb);
      }
    }
    else {
      tselem = TREESTORE(te);

      /* flag as a found item - we can then highlight it */
      tselem->flag |= TSE_SEARCHMATCH;

      /* filter subtree too */
      outliner_filter_subtree(
          space_outliner, bmain, scene, view_layer, &te->subtree, search_string, exclude_filter);
    }
  }

  /* if there are still items in the list, that means that there were still some matches */
  return (lb->is_empty() == false);
}

static void outliner_filter_tree(const Main &bmain,
                                 SpaceOutliner *space_outliner,
                                 const Scene *scene,
                                 ViewLayer *view_layer)
{
  char search_buff[sizeof(SpaceOutliner::search_string) + 2];
  const char *search_string;

  const eSpaceOutliner_Filter exclude_filter = outliner_exclude_filter_get(space_outliner);

  if (exclude_filter == 0) {
    return;
  }

  if (space_outliner->search_flags & SO_FIND_COMPLETE) {
    search_string = space_outliner->search_string;
  }
  else {
    /* Implicitly add heading/trailing wildcards if needed. */
    BLI_strncpy_ensure_pad(search_buff, space_outliner->search_string, '*', sizeof(search_buff));
    search_string = search_buff;
  }

  outliner_filter_subtree(space_outliner,
                          bmain,
                          scene,
                          view_layer,
                          &space_outliner->runtime->tree,
                          search_string,
                          exclude_filter);
}

/* The collection hierarchy uses ObjectsChildrenBuilder's own map. Flat
 * View Layers and Scenes still use outliner_make_object_parent_hierarchy.
 * Pair this guard with the write in TreeElementIDObject::expand. */
bool mixar_uses_newid(const SpaceOutliner &space)
{
  return space.outlinevis != SO_VIEW_LAYER || (space.filter & SO_FILTER_NO_COLLECTION);
}

static void outliner_clear_newid_from_main(Main *bmain)
{
  ID *id_iter;
  FOREACH_MAIN_ID_BEGIN (bmain, id_iter) {
    id_iter->newid = nullptr;
  }
  FOREACH_MAIN_ID_END;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Main Tree Building API
 * \{ */

#include "mixar_outliner_leaf.inc"

#include "mixar_outliner_finish.inc"
#include "mixar_outliner_oracle.inc"

void outliner_build_tree(Main *mainvar,
                         WorkSpace *workspace,
                         Scene *scene,
                         ViewLayer *view_layer,
                         SpaceOutliner *space_outliner,
                         ARegion *region)
{
  /* Are we looking for something - we want to tag parents to filter child matches
   * - NOT in data-blocks view - searching all data-blocks takes way too long to be useful
   * - this variable is only set once per tree build */
  if (space_outliner->search_string[0] != 0 && space_outliner->outlinevis != SO_DATA_API &&
      ED_outliner_support_searching(space_outliner))
  {
    space_outliner->search_flags |= SO_SEARCH_RECURSIVE;
  }
  else {
    space_outliner->search_flags &= ~SO_SEARCH_RECURSIVE;
  }

  const bool pending_store = space_outliner->runtime->rebind || space_outliner->storeflag &
                             (SO_TREESTORE_REBUILD | SO_TREESTORE_CLEANUP);
  if (space_outliner->runtime->tree_hash && (space_outliner->storeflag & SO_TREESTORE_REBUILD) &&
      space_outliner->treestore)
  {
    space_outliner->runtime->tree_hash->rebuild_from_treestore(*space_outliner->treestore);
  }
  space_outliner->storeflag &= ~SO_TREESTORE_REBUILD;

  bool mismatch = false;
  auto *prior = space_outliner->runtime->index.get();
  const bool values = prior && std::exchange(prior->value_redraw, false);
  const bool keep = (region->runtime->do_draw & RGN_DRAW_NO_REBUILD) && !pending_store;
  if (values && keep) {
    if (prior->sort_stable && prior->layer == view_layer && prior->scene == scene->id.session_uid) {
      outliner_stats::record("value");
      if (verify_tree(*mainvar, *workspace, *scene, *view_layer, *space_outliner, "VALUE")) {
        return;
      }
      mismatch = true;
    }
  }
  else if (keep) {
    BLI_assert_msg(space_outliner->runtime->tree_display != nullptr,
                   "Skipping rebuild before tree was built properly, a full redraw should be "
                   "triggered instead");
    if (!prior || !space_outliner->runtime->leaves ||
        verify_tree(*mainvar, *workspace, *scene, *view_layer, *space_outliner, "REDRAW"))
    {
      return;
    }
    mismatch = true;
  }

  /* Enable for benchmarking. Starts a timer, results will be printed on function exit. */
  // SCOPED_TIMER("Outliner Rebuild");
  // SCOPED_TIMER_AVERAGED("Outliner Rebuild");

  OutlinerTreeElementFocus focus{};

  outliner_stats::reason = nullptr;
  bool unchanged = false;
  const double check_start = BLI_time_now_seconds();
  const bool rebound = space_outliner->runtime->rebind;
  const bool accepted = !mismatch &&
      patch_leaf(*mainvar, *space_outliner, *scene, *view_layer, unchanged, *region, focus);
  space_outliner->runtime->rebind = false;
  if (const char *profile = std::getenv("MIXAR_OUTLINER_PROFILE"); profile && STREQ(profile, "1")) {
    std::fprintf(stderr, "OUTLINER_CHECK %s ms=%.3f\n",
                 accepted ? (unchanged ? "retain" : "patch") : "decline",
                 (BLI_time_now_seconds() - check_start) * 1000);
  }
  if (accepted) {
    outliner_stats::record(unchanged ? "retain" : "patch");
    if (!unchanged) {
      finish_tree(mainvar, scene, view_layer, space_outliner);
      /* Custom sort writes the sibling indices. Capture the resulting order. */
      if (space_outliner->sort_method == SO_SORT_CUSTOM) {
        auto &rt = *space_outliner->runtime;
        auto &order = rt.leaves->order;
        int64_t cursor = 0;
        LayerCollection *root = view_layer->layer_collections.first();
        if (!rt.index || !root || !refresh_custom_order(*root, order, cursor) ||
            cursor != order.size())
        {
          rt.leaf_refusal = "order_refresh";
          outliner_stats::decline(rt.leaf_refusal);
          rt.leaves.reset();
        }
      }
    }
    const char *kind = !unchanged ? "PATCH" : rebound ? "REBIND" : "UNCHANGED";
    if (verify_tree(*mainvar, *workspace, *scene, *view_layer, *space_outliner, kind)) {
      outliner_restore_scrolling_position(space_outliner, region, &focus);
      return;
    }
    mismatch = true;
  }
  if (!focus.tselem) {
    outliner_store_scrolling_position(space_outliner, region, &focus);
  }
  outliner_stats::record("full", mismatch ? "verify" : outliner_stats::reason);
  outliner_stats::reason = nullptr;
  auto storage = std::move(space_outliner->runtime->leaves);
  {
    Mixar_StallScope scope("outliner", "free");
    outliner_cleanup_tree(space_outliner);
  }

  space_outliner->runtime->tree_display = AbstractTreeDisplay::create_from_display_mode(
      space_outliner->outlinevis, *space_outliner);

  /* All tree displays should be created as sub-classes of AbstractTreeDisplay. */
  BLI_assert(space_outliner->runtime->tree_display != nullptr);

  TreeSourceData source_data{*mainvar, *workspace, *scene, *view_layer};
  {
    Mixar_StallScope scope("outliner", "elements");
    space_outliner->runtime->tree = ListBaseT<TreeElement>{
        space_outliner->runtime->tree_display->build_tree(source_data)};
  }
  finish_tree(mainvar, scene, view_layer, space_outliner);
  remember_leaves(*space_outliner, *scene, *view_layer, std::move(storage));
  space_outliner->runtime->leaf_refusal = outliner_stats::reason ? outliner_stats::reason : "invalidated";
  outliner_restore_scrolling_position(space_outliner, region, &focus);
  /* `ID.newid` pointer is abused when building tree, DO NOT call #BKE_main_id_newptr_and_tag_clear
   * as this expects valid IDs in this pointer, not random unknown data. */
  if (mixar_uses_newid(*space_outliner)) {
    outliner_clear_newid_from_main(mainvar);
  }
}

/** \} */

}  // namespace blender::ed::outliner
