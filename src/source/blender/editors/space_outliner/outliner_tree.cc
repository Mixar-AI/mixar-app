/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spoutliner
 */

#include <algorithm>
#include <climits>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <optional>
#include <new>
#include "WM_stall_monitor.hh"
#include <utility>

#include "MEM_guardedalloc.h"

#include "DNA_action_types.h"
#include "DNA_armature_types.h"
#include "DNA_anim_types.h"
#include "DNA_collection_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_modifier_types.h"

#include "BLI_fnmatch.hh"
#include "BLI_listbase.hh"
#include "BLI_mixar_outliner_stats.hh"
#include "BLI_map.hh"
#include "BLI_mempool.hh"
#include "BLI_rect.hh"
#include "BLI_set.hh"
#include "BLI_task.hh"
#include "BLI_time.hh"
#include "BLI_string.hh"
#include "BLI_utildefines.hh"

#include "BLT_translation.hh"
#include "BKE_armature.hh"
#include "BKE_collection.hh"
#include "BKE_layer.hh"
#include "BKE_library.hh"
#include "DNA_scene_types.h"
#include "BKE_main.hh"
#include "BKE_modifier.hh"
#include "BKE_outliner_treehash.hh"
#include "BKE_screen.hh"

#include "ED_outliner.hh"
#include "ED_screen.hh"

#include "UI_interface.hh"

#include "outliner_intern.hh"
#include "tree/tree_display.hh"
#include "tree/tree_element.hh"
#include "tree/tree_element_id.hh"
#include "tree/tree_element_layer_collection.hh"

#ifdef WIN32
#  include "BLI_math_base_c.hh" /* M_PI */
#endif

namespace blender::ed::outliner {

/* prototypes */
static eSpaceOutliner_Filter outliner_exclude_filter_get(const SpaceOutliner *space_outliner);

/* -------------------------------------------------------------------- */
/** \name Persistent Data
 * \{ */

static void outliner_storage_cleanup(SpaceOutliner *space_outliner)
{
  BLI_mempool *ts = space_outliner->treestore;

  if (ts) {
    TreeStoreElem *tselem;
    int unused = 0;

    /* each element used once, for ID blocks with more users to have each a treestore */
    BLI_mempool_iter iter;

    BLI_mempool_iternew(ts, &iter);
    while ((tselem = static_cast<TreeStoreElem *>(BLI_mempool_iterstep(&iter)))) {
      tselem->used = 0;
    }

    /* cleanup only after reading file or undo step, and always for
     * RNA data-blocks view in order to save memory */
    const bool cleanup = space_outliner->storeflag & SO_TREESTORE_CLEANUP;
    if (cleanup) {
      space_outliner->storeflag &= ~SO_TREESTORE_CLEANUP;

      BLI_mempool_iternew(ts, &iter);
      while ((tselem = static_cast<TreeStoreElem *>(BLI_mempool_iterstep(&iter)))) {
        if (tselem->id == nullptr) {
          unused++;
        }
      }

      if (unused) {
        if (BLI_mempool_len(ts) == unused) {
          BLI_mempool_destroy(ts);
          space_outliner->treestore = nullptr;
          space_outliner->runtime->tree_hash = nullptr;
        }
        else {
          TreeStoreElem *tsenew;
          BLI_mempool *new_ts = BLI_mempool_create(
              sizeof(TreeStoreElem), BLI_mempool_len(ts) - unused, 512, BLI_MEMPOOL_ALLOW_ITER);
          BLI_mempool_iternew(ts, &iter);
          while ((tselem = static_cast<TreeStoreElem *>(BLI_mempool_iterstep(&iter)))) {
            if (tselem->id) {
              tsenew = static_cast<TreeStoreElem *>(BLI_mempool_alloc(new_ts));
              *tsenew = *tselem;
            }
          }
          BLI_mempool_destroy(ts);
          space_outliner->treestore = new_ts;
          if (space_outliner->runtime->tree_hash) {
            /* update hash table to fix broken pointers */
            space_outliner->runtime->tree_hash->rebuild_from_treestore(*space_outliner->treestore);
          }
        }
      }
    }
    /* A cleanup can leave the duplicate-user cursor at the last
     * occurrence, even when no element was removed. The next ordinary
     * rebuild starts from the first. Use that order for retained trees. */
    if (space_outliner->runtime->tree_hash &&
        (!cleanup || (space_outliner->outlinevis == SO_VIEW_LAYER &&
                      space_outliner->filter == SO_FILTER_NO_VIEW_LAYERS)))
    {
      space_outliner->runtime->tree_hash->clear_used();
    }
  }
}

static void check_persistent(
    SpaceOutliner *space_outliner, TreeElement *te, ID *id, short type, short nr)
{
  if (space_outliner->treestore == nullptr) {
    /* If treestore was not created in `readfile.cc`, create it here. */
    space_outliner->treestore = BLI_mempool_create(
        sizeof(TreeStoreElem), 1, 512, BLI_MEMPOOL_ALLOW_ITER);
  }
  if (space_outliner->runtime->tree_hash == nullptr) {
    space_outliner->runtime->tree_hash = treehash::TreeHash::create_from_treestore(
        *space_outliner->treestore);
  }

  /* find any unused tree element in treestore and mark it as used
   * (note that there may be multiple unused elements in case of linked objects) */
  TreeStoreElem *tselem = space_outliner->runtime->tree_hash->lookup_unused(type, nr, id);
  if (tselem) {
    te->store_elem = tselem;
    tselem->used = 1;
    return;
  }

  /* add 1 element to treestore */
  tselem = static_cast<TreeStoreElem *>(BLI_mempool_alloc(space_outliner->treestore));
  tselem->type = eTreeStoreElemType(type);
  tselem->nr = type ? nr : 0;
  tselem->id = id;
  tselem->used = 0;
  tselem->flag = TSE_CLOSED;
  /* Claim a new occurrence immediately. Preserve the first-use open rule
   * from TreeDisplayViewLayer before marking a layer as used. */
  if (space_outliner->outlinevis == SO_VIEW_LAYER &&
      space_outliner->filter == SO_FILTER_NO_VIEW_LAYERS && !space_outliner->search_string[0]) {
    if (type == TSE_LAYER_COLLECTION && ID_IS_EDITABLE(id) && !ID_IS_OVERRIDE_LIBRARY(id)) {
      tselem->flag &= ~TSE_CLOSED;
    }
    tselem->used = 1;
  }
  te->store_elem = tselem;
  space_outliner->runtime->tree_hash->add_element(*tselem);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Tree Management
 * \{ */

void outliner_free_tree(ListBaseT<TreeElement> *tree)
{
  for (TreeElement &element : tree->items_mutable()) {
    outliner_free_tree_element(&element, tree);
  }
}

void outliner_cleanup_tree(SpaceOutliner *space_outliner)
{
  space_outliner->runtime->leaves.reset();
  space_outliner->runtime->index.reset();
  outliner_free_tree(&space_outliner->runtime->tree);
  outliner_storage_cleanup(space_outliner);
}

void outliner_free_tree_element(TreeElement *element, ListBaseT<TreeElement> *parent_subtree)
{
  BLI_assert(BLI_findindex(parent_subtree, element) > -1);
  BLI_remlink(parent_subtree, element);

  outliner_free_tree(&element->subtree);

  if (element->flag & TE_FREE_NAME) {
    MEM_delete(element->name);
  }
  /* The display owns the row slabs. Destruct polymorphic payloads individually. */
  element->~TreeElement();
}

bool outliner_requires_rebuild_on_select_or_active_change(const SpaceOutliner *space_outliner)
{
  eSpaceOutliner_Filter exclude_flags = outliner_exclude_filter_get(space_outliner);
  /* Need to rebuild tree to re-apply filter if select/active changed while filtering based on
   * select/active. */
  return exclude_flags & (SO_FILTER_OB_STATE_SELECTED | SO_FILTER_OB_STATE_ACTIVE);
}

TreeElement *AbstractTreeDisplay::add_id_element(const TreeElementAddParams &params, ID *id)
{
  if (id == nullptr) {
    return nullptr;
  }
  /* Real ID, ensure we do not get non-outliner ID types here... */
  BLI_assert(TREESTORE_ID_TYPE(id));

  TreeElement *te = add_element_impl(
      params,
      TSE_SOME_ID,
      id,
      nullptr,
      false,
      [&](TreeElement &legacy_te) -> std::unique_ptr<AbstractTreeElement> {
        return TreeElementID::create_from_id(legacy_te, *id);
      });
  BLI_assert_msg(te->abstract_element != nullptr,
                 "Expected this ID type to be ported to new Outliner tree-element design");
  return te;
}

TreeElement *AbstractTreeDisplay::add_element_impl(
    const TreeElementAddParams &params,
    const short type,
    ID *owner_id,
    const void *persistent_ptr,
    const bool allow_null_identity,
    FunctionRef<std::unique_ptr<AbstractTreeElement>(TreeElement &)> construct_fn)
{
  ListBaseT<TreeElement> *lb = params.lb ? params.lb :
                                           (params.parent ? &params.parent->subtree : nullptr);
  BLI_assert_msg(lb != nullptr, "Either a sub-tree or a parent to add the element to is required");

  /* Pointer to store in #TreeStoreElem.id to identify the element over rebuilds and reconstruct it
   * on file read. This is never an arbitrary pointer that happens to be reinterpreted as an ID: it
   * is either an actual ID, or a pointer the element type explicitly nominated for identification
   * purposes only. */
  ID *persistent_dataptr = owner_id ? owner_id :
                                      static_cast<ID *>(const_cast<void *>(persistent_ptr));
  if (persistent_dataptr == nullptr && !allow_null_identity) {
    /* Nothing to identify the element by, so it could not be recognized over rebuilds. Matches the
     * behavior of the `void *` #add_element(), which skips such elements entirely. */
    return nullptr;
  }

  const short index = short(params.index);

  if (!row_storage_) {
    row_storage_ = BLI_memarena_new(BLI_MEMARENA_STD_BUFSIZE, "Outliner rows");
  }
  static_assert(alignof(TreeElement) <= 8);
  TreeElement *te = new (BLI_memarena_alloc(row_storage_, sizeof(TreeElement))) TreeElement();
  /* add to the visual tree */
  BLI_addtail(lb, te);
  /* add to the storage */
  if (replay_) {
    te->store_elem = new (BLI_memarena_alloc(row_storage_, sizeof(TreeStoreElem))) TreeStoreElem();
    te->store_elem->type = eTreeStoreElemType(type);
    te->store_elem->nr = type ? index : 0;
    te->store_elem->id = persistent_dataptr;
    te->store_elem->used = 1;
    te->store_elem->flag = TSE_CLOSED;
  }
  else {
    check_persistent(&space_outliner_, te, persistent_dataptr, type, index);
  }

  /* if we are searching for something expand to see child elements */
  if (SEARCHING_OUTLINER(&space_outliner_)) {
    TREESTORE(te)->flag |= TSE_CHILDSEARCH;
  }

  te->creation_index = creation_index_++;
  te->parent = params.parent;
  te->index = index; /* For data arrays. */

  /* Note that this may fail, #TreeElementID::create_from_id() returns null for ID types the
   * Outliner doesn't build elements for (e.g. deprecated ones). */
  te->abstract_element = construct_fn(*te);
  if (te->abstract_element == nullptr) {
    return te;
  }
  /* Let the new element inherit the tree display that creates this current tree. */
  te->abstract_element->display_ = this;

#include "mixar_outliner_bind.inc"

  /* Element types are expected to have their name set at this point! */
  BLI_assert(te->name != nullptr);

  if (params.expand) {
    tree_element_expand(*te->abstract_element, space_outliner_);
  }

  return te;
}

BLI_INLINE void outliner_add_collection_init(TreeElement *te, Collection *collection)
{
  te->name = BKE_collection_ui_name_get(collection);
  te->directdata = collection;
}

BLI_INLINE void outliner_add_collection_objects(AbstractTreeDisplay &tree_display,
                                                ListBaseT<TreeElement> *tree,
                                                Collection *collection,
                                                TreeElement *parent)
{
  for (CollectionObject &cob : collection->gobject) {
    tree_display.add_id_element({.lb = tree, .parent = parent}, reinterpret_cast<ID *>(cob.ob));
  }
}

TreeElement *outliner_add_collection_recursive(AbstractTreeDisplay &tree_display,
                                               SpaceOutliner *space_outliner,
                                               Collection *collection,
                                               TreeElement *ten)
{
  outliner_add_collection_init(ten, collection);

  for (CollectionChild &child : collection->children) {
    tree_display.add_id_element({.lb = &ten->subtree, .parent = ten}, &child.collection->id);
  }

  if (space_outliner->outlinevis != SO_SCENES) {
    outliner_add_collection_objects(tree_display, &ten->subtree, collection, ten);
  }

  return ten;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Tree Sorting Helper
 *
 * Generic tree building helpers, the order these are called is top to bottom.
 * \{ */

struct tTreeSort {
  TreeElement *te;
  ID *id;
  const char *name;
  short idcode;
};

/* Move children that are not in the collection to the end of the list. */
static std::optional<bool> treesort_child_not_in_collection(const tTreeSort &x1,
                                                            const tTreeSort &x2)
{
  /* Among objects first come the ones in the collection, followed by the ones not on it.
   * This way we can have the dashed lines in a separate style connecting the former. */
  if ((x1.te->flag & TE_CHILD_NOT_IN_COLLECTION) != (x2.te->flag & TE_CHILD_NOT_IN_COLLECTION)) {
    return (x2.te->flag & TE_CHILD_NOT_IN_COLLECTION) != 0;
  }
  return std::nullopt;
}

static bool treesort_alpha(const tTreeSort &x1, const tTreeSort &x2)
{
  const int comp = BLI_strcasecmp_natural(x1.name, x2.name);

  return comp < 0;
}

static bool treesort_alpha_ob(const tTreeSort &x1, const tTreeSort &x2)
{
  const bool a_is_ob = (x1.idcode == ID_OB);
  const bool b_is_ob = (x2.idcode == ID_OB);

  if (a_is_ob && b_is_ob) {
    if (std::optional<bool> comp = treesort_child_not_in_collection(x1, x2)) {
      return *comp;
    }
  }

  return outliner_treesort_tiebreak(a_is_ob, x1.name, b_is_ob, x2.name);
}

struct OutlinerSortMaps {
  /* A linked row (e.g. a modifier target) can write a sibling index
   * already read by its real occurrence. Recheck conflicting writes
   * before treating the resulting order as a fixed point. */
  struct Write {
    int initial;
    int count = 0;
  };
  Map<int *, Write> writes;
  void assign(int &slot, int index)
  {
    Write &write = writes.lookup_or_add(&slot, Write{slot});
    ++write.count;
    slot = index;
  }

  Map<std::pair<Collection *, Object *>, CollectionObject *> collection_and_object_to_cob_map;
  Map<Object *, CollectionObject *> object_to_any_cob_map;
};

static int get_sort_index(const tTreeSort &x,
                          const OutlinerSortMaps &sort_maps,
                          const Map<Collection *, CollectionChild *> &collection_map,
                          Collection *collection,
                          const bool is_parented_object)
{
  if (x.idcode == ID_OB) {
    Object *ob = reinterpret_cast<Object *>(x.id);
    CollectionObject *cob = sort_maps.collection_and_object_to_cob_map.lookup_default(
        {collection, ob}, nullptr);
    if (cob == nullptr) {
      cob = sort_maps.object_to_any_cob_map.lookup_default(ob, nullptr);
    }
    if (cob) {
      int sort_idx = is_parented_object ? cob->parented_sort_index : cob->sort_index;
      if (sort_idx >= 0) {
        return sort_idx;
      }
    }
  }
  else {
    Collection *child_col = outliner_collection_from_tree_element(x.te);
    if (child_col != nullptr) {
      CollectionChild *cc = collection_map.lookup_default(child_col, nullptr);
      if (cc && cc->sort_index >= 0) {
        return cc->sort_index;
      }
    }
  }
  return INT_MAX;
}
/* Sort object/collection entries in a parent collection by their `sort_index`,
 * using natural-name order only as a tie-breaker. Non-object/non-collection entries
 * keep their existing relative order. */
static bool treesort_custom(const tTreeSort &x1,
                            const tTreeSort &x2,
                            const OutlinerSortMaps &sort_maps,
                            const Map<Collection *, CollectionChild *> &collection_child_map,
                            Collection *collection,
                            const bool is_parented_object)
{
  const bool x1_valid = (x1.idcode == ID_OB) || outliner_is_collection_tree_element(x1.te);
  const bool x2_valid = (x2.idcode == ID_OB) || outliner_is_collection_tree_element(x2.te);

  if (!x1_valid || !x2_valid) {
    return false;
  }

  int x1_sort_index = get_sort_index(
      x1, sort_maps, collection_child_map, collection, is_parented_object);
  int x2_sort_index = get_sort_index(
      x2, sort_maps, collection_child_map, collection, is_parented_object);
  if (x1_sort_index == x2_sort_index) {
    return treesort_alpha_ob(x1, x2);
  }

  return x1_sort_index < x2_sort_index;
}

#include "outliner_tree_sort.inc"
#include "outliner_tree_build.inc"
