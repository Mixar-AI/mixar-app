/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* this is nice option for later? doesn't look too useful... */
#if 0
static int treesort_obtype_alpha(const void *v1, const void *v2)
{
  const tTreeSort *x1 = v1, *x2 = v2;

  /* first put objects last (hierarchy) */
  if (x1->idcode == ID_OB && x2->idcode != ID_OB) {
    return 1;
  }
  else if (x2->idcode == ID_OB && x1->idcode != ID_OB) {
    return -1;
  }
  else {
    /* 2nd we check ob type */
    if (x1->idcode == ID_OB && x2->idcode == ID_OB) {
      if (((Object *)x1->id)->type > ((Object *)x2->id)->type) {
        return 1;
      }
      else if (((Object *)x1->id)->type > ((Object *)x2->id)->type) {
        return -1;
      }
      else {
        return 0;
      }
    }
    else {
      int comp = BLI_strcasecmp_natural(x1->name, x2->name);

      if (comp > 0) {
        return 1;
      }
      else if (comp < 0) {
        return -1;
      }
      return 0;
    }
  }
}
#endif

/* sort happens on each subtree individual */
static void outliner_sort(ListBaseT<TreeElement> *lb)
{
  /* Sorting trying to handle these cases:
   * - contents of collections (where contained collections
   *   come first, stay first and are not sorted, followed by
   *   objects etc - which ARE sorted).
   * - contents of "Vertex Groups" (these ARE all sorted, nothing
   *   else in there).
   * - contents of armature data (where optional contained bone
   *   collections [editmode] come last, stay last and are not sorted)
   *   with bones coming first (and ARE sorted).
   */

  TreeElement *last_te = lb->last();
  if (last_te == nullptr) {
    return;
  }
  TreeStoreElem *last_tselem = TREESTORE(last_te);

  /* Check if we are expanding Armature data and if there are bone collections. */
  const TreeElement *first_te = lb->first();
  const TreeStoreElem *first_tselem = TREESTORE(first_te);
  const bool inside_armature_data = ELEM(
      first_tselem->type, TSE_BONE, TSE_EBONE, TSE_POSE_CHANNEL);
  const bool has_armature_data_bone_collections = ELEM(last_tselem->type,
                                                       TSE_BONE_COLLECTION_BASE);

  /* Sorting rules; only object lists, ID lists, bones or deform-groups. */
  if (inside_armature_data || ELEM(last_tselem->type, TSE_DEFGROUP, TSE_ID_BASE) ||
      ((last_tselem->type == TSE_SOME_ID) && (last_te->idcode == ID_OB)))
  {
    if (first_te != last_te) {
      const int totelem = lb->count();
      Vector<tTreeSort> tear_vec(totelem);
      tTreeSort *tear = tear_vec.data();
      tTreeSort *tp = tear;

      for (TreeElement &te : *lb) {
        TreeStoreElem *tselem = TREESTORE(&te);
        tp->te = &te;
        tp->name = te.name;
        tp->idcode = te.idcode;

        if (!ELEM(tselem->type, TSE_SOME_ID, TSE_DEFGROUP, TSE_BONE, TSE_EBONE, TSE_POSE_CHANNEL))
        {
          tp->idcode = 0; /* Don't sort this. */
        }
        if (ELEM(tselem->type, TSE_ID_BASE, TSE_DEFGROUP, TSE_BONE, TSE_EBONE, TSE_POSE_CHANNEL)) {
          tp->idcode = 1; /* Do sort this. */
        }
        tp++;
      }

      bool relink = true;
      /* Just sort alphabetically (but keep bone collections last when inside armature data). */
      if (tear->idcode == 1) {
        const int skip_back = has_armature_data_bone_collections ? 1 : 0;
        std::sort(tear, tear + totelem - skip_back, treesort_alpha);
      }
      else {
        /* keep beginning of list */
        int skip_front = 0;
        for (tp = tear, skip_front = 0; skip_front < totelem; skip_front++, tp++) {
          if (tp->idcode) {
            break;
          }
        }

        /* Stable sorting an already ordered suffix preserves every link. */
        if (skip_front == totelem ||
            std::is_sorted(tear + skip_front, tear + totelem, treesort_alpha_ob))
        {
          relink = false;
        }
        else {
          std::stable_sort(tear + skip_front, tear + totelem, treesort_alpha_ob);
        }
      }

      if (relink) {
        lb->clear_no_delete();
        tp = tear;
        for (int i = 0; i < totelem; i++, tp++) {
          BLI_addtail(lb, tp->te);
        }
      }
    }
  }

  for (TreeElement &te_iter : *lb) {
    outliner_sort(&te_iter.subtree);
  }
}

static void outliner_sort_custom(Main *bmain,
                                 Scene *scene,
                                 ListBaseT<TreeElement> *lb,
                                 OutlinerSortMaps &sort_maps)
{
  TreeElement *last_te = lb->last();
  if (last_te == nullptr) {
    return;
  }

  Collection *collection = nullptr;
  bool is_parented_object = false;
  if (last_te->parent != nullptr) {
    collection = outliner_collection_from_tree_element(last_te->parent);
    if (collection == nullptr) {
      for (TreeElement *te_parent = last_te->parent; te_parent != nullptr;
           te_parent = te_parent->parent)
      {
        collection = outliner_collection_from_tree_element(te_parent);
        if (collection != nullptr) {
          break;
        }
      }
      if (last_te->parent->idcode == ID_OB) {
        is_parented_object = true;
      }
    }
  }

  Map<Collection *, CollectionChild *> collection_child_map;
  if (collection != nullptr) {
    int totelem = lb->count();

    if (totelem >= 1) {
      Vector<tTreeSort> tear_vec(totelem);
      tTreeSort *tear = tear_vec.data();
      tTreeSort *tp = tear;

      for (TreeElement &te : *lb) {
        TreeStoreElem *tselem = TREESTORE(&te);
        tp->te = &te;
        tp->name = te.name;
        tp->idcode = te.idcode;
        tp->id = tselem->id;

        if (outliner_is_collection_tree_element(&te)) {
          Collection *child_col = outliner_collection_from_tree_element(&te);
          if (child_col != nullptr) {
            CollectionChild *cc = BKE_collection_child_find(collection, child_col);
            if (cc != nullptr) {
              collection_child_map.add_new(child_col, cc);
            }
          }
        }
        tp++;
      }

      auto treesort_custom_fn =
          [&sort_maps, &collection_child_map, collection, is_parented_object](const tTreeSort &a,
                                                                              const tTreeSort &b) {
            return treesort_custom(
                a, b, sort_maps, collection_child_map, collection, is_parented_object);
          };

      std::stable_sort(tear, tear + totelem, treesort_custom_fn);
      int index = 0;
      for (tTreeSort element : tear_vec) {
        if (element.idcode == ID_OB) {
          Object *ob = reinterpret_cast<Object *>(element.id);
          CollectionObject *cob = sort_maps.collection_and_object_to_cob_map.lookup_default(
              {collection, ob}, nullptr);
          if (cob == nullptr) {
            cob = sort_maps.object_to_any_cob_map.lookup_default(ob, nullptr);
          }
          if (cob != nullptr) {
            if (is_parented_object) {
              sort_maps.assign(cob->parented_sort_index, index++);
            }
            else {
              sort_maps.assign(cob->sort_index, index++);
            }
          }
        }
        else {
          Collection *child_col = outliner_collection_from_tree_element(element.te);
          if (child_col != nullptr) {
            CollectionChild *cc = collection_child_map.lookup_default(child_col, nullptr);
            if (cc != nullptr) {
              sort_maps.assign(cc->sort_index, index++);
            }
          }
        }
      }

      lb->clear_no_delete();
      tp = tear;
      for (int i = 0; i < totelem; i++, tp++) {
        BLI_addtail(lb, tp->te);
      }
    }
  }

  for (TreeElement &te_iter : *lb) {
    outliner_sort_custom(bmain, scene, &te_iter.subtree, sort_maps);
  }
}

static void map_all_objects_to_collection(Collection *collection, OutlinerSortMaps &sort_maps)
{
  for (CollectionObject &cob : collection->gobject) {
    sort_maps.collection_and_object_to_cob_map.add_overwrite({collection, cob.ob}, &cob);
    sort_maps.object_to_any_cob_map.add_overwrite(cob.ob, &cob);
  }
  for (CollectionChild &child : collection->children) {
    map_all_objects_to_collection(child.collection, sort_maps);
  }
}
static bool outliner_sort_custom(Main *bmain, Scene *scene, ListBaseT<TreeElement> *lb)
{
  OutlinerSortMaps sort_maps;
  if (scene != nullptr) {
    map_all_objects_to_collection(scene->master_collection, sort_maps);
  }

  outliner_sort_custom(bmain, scene, lb, sort_maps);
  for (const auto item : sort_maps.writes.items()) {
    if (item.value.count > 1 && item.value.initial != *item.key) {
      return false;
    }
  }
  return true;
}
/** \} */

/* -------------------------------------------------------------------- */
/** \name Tree Filtering Helper
 * \{ */

struct OutlinerTreeElementFocus {
  TreeStoreElem *tselem;
  int ys;
};

/**
 * Bring the outliner scrolling back to where it was in relation to the original focus element
 * Caller is expected to handle redrawing of ARegion.
 */
static void outliner_restore_scrolling_position(SpaceOutliner *space_outliner,
                                                ARegion *region,
                                                OutlinerTreeElementFocus *focus)
{
  View2D *v2d = &region->v2d;

  if (focus->tselem != nullptr) {
    outliner_set_coordinates(region, space_outliner);

    TreeElement *te_new = outliner_find_tree_element(&space_outliner->runtime->tree,
                                                     focus->tselem);

    if (te_new != nullptr) {
      int ys_new = te_new->ys;
      int ys_old = focus->ys;

      float y_move = std::min(float(ys_new - ys_old), -v2d->cur.ymax);
      BLI_rctf_translate(&v2d->cur, 0, y_move);
    }
    else {
      return;
    }
  }
}

static bool test_collection_callback(TreeElement *te)
{
  return outliner_is_collection_tree_element(te);
}

static bool test_object_callback(TreeElement *te)
{
  TreeStoreElem *tselem = TREESTORE(te);
  return ((tselem->type == TSE_SOME_ID) && (te->idcode == ID_OB));
}

/**
 * See if TreeElement or any of its children pass the callback_test.
 */
static TreeElement *outliner_find_first_desired_element_at_y_recursive(
    const SpaceOutliner *space_outliner,
    TreeElement *te,
    const float limit,
    bool (*callback_test)(TreeElement *))
{
  if (callback_test(te)) {
    return te;
  }

  if (TSELEM_OPEN(te->store_elem, space_outliner)) {
    for (TreeElement &te_iter : te->subtree) {
      TreeElement *te_sub = outliner_find_first_desired_element_at_y_recursive(
          space_outliner, &te_iter, limit, callback_test);
      if (te_sub != nullptr) {
        return te_sub;
      }
    }
  }

  return nullptr;
}

/**
 * Find the first element that passes a test starting from a reference vertical coordinate
 *
 * If the element that is in the position is not what we are looking for, keep looking for its
 * children, siblings, and eventually, aunts, cousins, distant families, ... etc.
 *
 * Basically we keep going up and down the outliner tree from that point forward, until we find
 * what we are looking for. If we are past the visible range and we can't find a valid element
 * we return nullptr.
 */
static TreeElement *outliner_find_first_desired_element_at_y(const SpaceOutliner *space_outliner,
                                                             const float view_co,
                                                             const float view_co_limit)
{
  TreeElement *te = outliner_find_item_at_y(
      space_outliner, &space_outliner->runtime->tree, view_co);

  bool (*callback_test)(TreeElement *);
  if ((space_outliner->outlinevis == SO_VIEW_LAYER) &&
      (space_outliner->filter & SO_FILTER_NO_COLLECTION))
  {
    callback_test = test_object_callback;
  }
  else {
    callback_test = test_collection_callback;
  }

  while (te != nullptr) {
    TreeElement *te_sub = outliner_find_first_desired_element_at_y_recursive(
        space_outliner, te, view_co_limit, callback_test);
    if (te_sub != nullptr) {
      /* Skip the element if it was not visible to start with. */
      if (te->ys + UI_UNIT_Y > view_co_limit) {
        return te_sub;
      }
      return nullptr;
    }

    if (te->next) {
      te = te->next;
      continue;
    }

    if (te->parent == nullptr) {
      break;
    }

    while (te->parent) {
      if (te->parent->next) {
        te = te->parent->next;
        break;
      }
      te = te->parent;
    }
  }

  return nullptr;
}

/**
 * Store information of current outliner scrolling status to be restored later.
 *
 * Finds the top-most collection visible in the outliner and populates the
 * #OutlinerTreeElementFocus struct to retrieve this element later to make sure it is in the same
 * original position as before filtering.
 */
static void outliner_store_scrolling_position(SpaceOutliner *space_outliner,
                                              ARegion *region,
                                              OutlinerTreeElementFocus *focus)
{
  float limit = region->v2d.cur.ymin;

  outliner_set_coordinates(region, space_outliner);

  TreeElement *te = outliner_find_first_desired_element_at_y(
      space_outliner, region->v2d.cur.ymax, limit);

  if (te != nullptr) {
    focus->tselem = TREESTORE(te);
    focus->ys = te->ys;
  }
  else {
    focus->tselem = nullptr;
  }
}

static eSpaceOutliner_Filter outliner_exclude_filter_get(const SpaceOutliner *space_outliner)
{
  eSpaceOutliner_Filter exclude_filter = space_outliner->filter & ~SO_FILTER_OB_STATE;

  if ((space_outliner->search_string[0] != 0) && ED_outliner_support_searching(space_outliner)) {
    exclude_filter |= SO_FILTER_SEARCH;
  }
  else {
    exclude_filter &= ~SO_FILTER_SEARCH;
  }

  /* Let's have this for the collection options at first. */
  if (!SUPPORT_FILTER_OUTLINER(space_outliner)) {
    return (exclude_filter & SO_FILTER_SEARCH);
  }

  if (space_outliner->filter & SO_FILTER_NO_OBJECT) {
    exclude_filter |= SO_FILTER_OB_TYPE;
  }

  switch (space_outliner->filter_state) {
    case SO_FILTER_OB_VISIBLE:
      exclude_filter |= SO_FILTER_OB_STATE_VISIBLE;
      break;
    case SO_FILTER_OB_SELECTED:
      exclude_filter |= SO_FILTER_OB_STATE_SELECTED;
      break;
    case SO_FILTER_OB_ACTIVE:
      exclude_filter |= SO_FILTER_OB_STATE_ACTIVE;
      break;
    case SO_FILTER_OB_SELECTABLE:
      exclude_filter |= SO_FILTER_OB_STATE_SELECTABLE;
      break;
    case SO_FILTER_OB_ALL:
    case SO_FILTER_OB_HIDDEN:
      break;
  }

  return exclude_filter;
}
