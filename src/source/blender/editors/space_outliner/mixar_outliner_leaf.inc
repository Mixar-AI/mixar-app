/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Check the actual layer traversal and every input to expansion, including the order in which
 * shared material occurrences claim persistent rows. Old addresses are opaque.
 * The display owns the slabs, so bound churn between arena resets. */
using outliner_stats::decline;

struct LeafHistory {
  struct Child {
    uint uid;
    int depth, type, code, index;
    std::string name;
    bool operator==(const Child &) const = default;
  };
  struct Key {
    uint uid = 0, data_uid = 0, parent_uid = 0, library_uid = 0, layer_uid = 0;
    bool overridden = false, simple = false;
    int sort = -1, parent_sort = -1, type = 0;
    std::string name;
    Vector<Child, 2> children;

    bool operator==(const Key &) const = default;
  };
  struct Input : Key {
    /* A binding for patching the live tree, excluded from Key. */
    const LayerCollection *layer = nullptr;
    bool leaf() const
    {
      return uid && ((!data_uid && children.is_empty()) ||
                     (children.size() == 1 && children[0].code == ID_ME &&
                      children[0].uid == data_uid));
    }
    bool references(uint id) const
    {
      for (const auto &child : children) {
        if (child.uid == id) {
          return true;
        }
      }
      return false;
    }
  };
  struct Entry {
    Input input;
    TreeElement *row;
    bool multiple = false;
  };
  Vector<Entry> order;
  struct Layer {
    TreeElement *row;
    int64_t marker, begin, end;
  };
  Vector<Layer> layers;
  std::string view;
  uint scene = 0;
  int64_t bases = 0;
  int sort = 0, patches = 0;
};

#include "mixar_outliner_inputs.inc"
#include "mixar_outliner_check.inc"

static bool leaf_policy(const SpaceOutliner &space)
{
  const char *mode = std::getenv("MIXAR_OUTLINER_RETAIN");
  if (mode && (STREQ(mode, "0") || STREQ(mode, "legacy"))) {
    return decline("disabled");
  }
  if (space.outlinevis != SO_VIEW_LAYER || space.search_string[0]) {
    return decline("display");
  }
  if (space.filter != SO_FILTER_NO_VIEW_LAYERS || space.filter_state != SO_FILTER_OB_ALL) {
    return decline("filter");
  }
  return ELEM(space.sort_method, SO_SORT_ALPHA, SO_SORT_CUSTOM) || decline("sort");
}

/* Keep a preorder marker for every layer, including empty ones. */
static bool layer_marker(LeafHistory::Input &marker, LayerCollection &lc, LayerCollection *parent)
{
  marker.layer = &lc;
  marker.parent_uid = parent ? parent->collection->id.session_uid : 0;
  marker.data_uid = lc.collection->id.session_uid;
  marker.name = lc.collection->id.name;
  if (parent) {
    const CollectionChild *link = BKE_collection_child_find(parent->collection, lc.collection);
    if (!link) {
      return decline("collection_link");
    }
    marker.sort = link->sort_index;
  }
  if (lc.flag & LAYER_COLLECTION_EXCLUDE) {
    return decline("excluded");
  }
  return true;
}

template<typename Visit>
static bool leaf_visit(LayerCollection &lc, ChildReplay &replay, Visit &visit, LayerCollection *parent = nullptr)
{
  LeafHistory::Input marker;
  if (!layer_marker(marker, lc, parent) || !visit(marker, nullptr)) {
    return false;
  }
  for (LayerCollection &child : lc.layer_collections) {
    if (!leaf_visit(child, replay, visit, &lc)) {
      return false;
    }
  }
  for (CollectionObject &cob : lc.collection->gobject) {
    LeafHistory::Input input;
    if (!leaf_input(lc, *cob.ob, input, &replay)) {
      return false;
    }
    input.sort = cob.sort_index;
    input.parent_sort = cob.parented_sort_index;
    if (!visit(input, cob.ob)) {
      return false;
    }
  }
  return true;
}

static TreeElement *layer_row(TreeElement &te, const void *layer)
{
  for (TreeElement &child : te.subtree) {
    if (child.store_elem->type == TSE_LAYER_COLLECTION) {
      if (child.directdata == layer) {
        return &child;
      }
      if (TreeElement *found = layer_row(child, layer)) {
        return found;
      }
    }
  }
  return nullptr;
}

#include "mixar_outliner_seed.inc"

/* Sorting updates only sibling indices, never membership. Refresh these
 * from live links in the same traversal order without rebinding every row
 * or rebuilding the saved names. Reject any unexpected structural drift. */
static bool refresh_custom_order(LayerCollection &lc,
                                 Vector<LeafHistory::Entry> &order,
                                 int64_t &cursor,
                                 LayerCollection *parent = nullptr)
{
  if (cursor >= order.size()) {
    return decline("order_length");
  }
  auto &marker = order[cursor++].input;
  if (marker.uid || marker.layer != &lc || marker.data_uid != lc.collection->id.session_uid) {
    return decline("order_layer");
  }
  if (parent) {
    const CollectionChild *link = BKE_collection_child_find(parent->collection, lc.collection);
    if (!link) {
      return decline("order_link");
    }
    marker.sort = link->sort_index;
  }
  for (LayerCollection &child : lc.layer_collections) {
    if (!refresh_custom_order(child, order, cursor, &lc)) {
      return false;
    }
  }
  for (CollectionObject &cob : lc.collection->gobject) {
    if (cursor >= order.size()) {
      return decline("order_end");
    }
    auto &input = order[cursor++].input;
    if (input.uid != cob.ob->id.session_uid || input.layer != &lc) {
      return decline("order_owner");
    }
    input.sort = cob.sort_index;
    input.parent_sort = cob.parented_sort_index;
  }
  return true;
}

static void reset_leaf_rows(ListBaseT<TreeElement> &tree)
{
  for (TreeElement &te : tree) {
    te.flag = TreeElementFlag(te.flag & TE_CHILD_NOT_IN_COLLECTION);
    te.xs = te.ys = te.xend = te.icon_width = te.row_index = te.row_end = 0;
    te.direct_objects = false;
    te.store_elem->used = 1;
    if (te.store_elem->type == TSE_VIEW_COLLECTION_BASE) {
      te.name = IFACE_("Scene Collection");
    }
    else if (te.store_elem->type == TSE_ANIM_DATA) {
      te.name = IFACE_("Animation");
    }
    else if (te.store_elem->type == TSE_DRIVER_BASE) {
      te.name = IFACE_("Drivers");
    }
    else if (te.store_elem->type == TSE_MODIFIER_BASE) {
      te.name = IFACE_("Modifiers");
    }
    reset_leaf_rows(te.subtree);
  }
}

static bool patch_leaf(Main &main, SpaceOutliner &space, Scene &scene, ViewLayer &view,
                       bool &unchanged, ARegion &region, OutlinerTreeElementFocus &focus)
{
  auto &rt = *space.runtime;
  auto &history = rt.leaves;
  if (!leaf_policy(space)) {
    return false;
  }
  if (!history) {
    return decline(rt.leaf_refusal);
  }
  if (history->view != view.name || history->scene != scene.id.session_uid ||
      history->sort != space.sort_method || history->patches >= 64 ||
      (space.storeflag & SO_TREESTORE_CLEANUP) || !rt.tree.first())
  {
    return decline("context");
  }
  if (rt.index && !rt.index->sort_stable) {
    return decline("sort_changed");
  }
  BKE_view_layer_synced_ensure(main, &scene, &view);
  LayerCollection *root = view.layer_collections.first();
  if (!root) {
    return decline("missing_root");
  }
  const int64_t bases = view.object_bases_array().size();
  if (history->bases == bases) {
    if (!rt.index) {
      return decline("missing_index");
    }
    if (!same_layers(*history, *root, view, space, scene)) {
      return false;
    }
    unchanged = true;
    rt.tree.first()->store_elem->flag &= ~TSE_CLOSED;
    return true;
  }
  if (rt.rebind || std::abs(history->bases - bases) != 1) {
    return decline("membership");
  }
  auto &order = history->order;
  int64_t cursor = 0, delta = -1;
  Object *add = nullptr;
  LeafHistory::Input added{};
  auto match = [&](const LeafHistory::Input &input, Object *ob) {
    if (cursor < order.size() && order[cursor].input == input &&
        order[cursor].input.layer == input.layer) {
      ++cursor;
      return true;
    }
    if (delta >= 0) {
      return decline("multiple_changes");
    }
    delta = cursor;
    if (cursor + 1 < order.size() && order[cursor].input.leaf() &&
        order[cursor + 1].input == input && order[cursor + 1].input.layer == input.layer)
    {
      cursor += 2;
      return true;
    }
    add = ob;
    added = input;
    return input.leaf() || decline("content_changed");
  };
  ChildReplay replay(space);
  if (!leaf_visit(*root, replay, match)) {
    return false;
  }
  if (delta < 0 && cursor + 1 == order.size() && order[cursor].input.leaf()) {
    delta = cursor++;
  }
  if (delta < 0 || cursor != order.size()) {
    return decline("incomplete_match");
  }
  /* A remap can already have invalidated the live index on removal. */
  if (!add && order[delta].multiple) {
    return decline("multiple_occurrences");
  }
  const auto &changed = add ? added : order[delta].input;
  TreeElement *parent = changed.layer == root ? rt.tree.first() :
                                               layer_row(*rt.tree.first(), changed.layer);
  if (!parent) {
    return decline("missing_layer");
  }
  TreeElement *object_parent = nullptr;
  for (auto &entry : order) {
    if (!entry.row || (!add && &entry == &order[delta])) {
      continue;
    }
    if (changed.parent_uid && entry.input.uid == changed.parent_uid) {
      if (object_parent || entry.input.layer != changed.layer || entry.multiple) {
        return decline("parent_occurrence");
      }
      object_parent = entry.row;
    }
    if (entry.input.uid == changed.uid || entry.input.parent_uid == changed.uid ||
        entry.input.references(changed.uid) ||
        (changed.data_uid && entry.input.references(changed.data_uid)) ||
        (entry.row->flag & (TE_DRAGGING | TE_FREE_NAME)))
    {
      return decline("dependent_row");
    }
    auto *ob = reinterpret_cast<Object *>(entry.row->store_elem->id);
    if (!ob || ob->id.session_uid != entry.input.uid) {
      return decline("stale_owner");
    }
    /* Matching content can have new internal allocations even on a leaf
     * patch. Refresh typed references before exposing surviving rows. */
    if (!entry.input.simple) {
      LeafHistory::Input key;
      if (!replay.capture(*ob, key, entry.row)) {
        return decline("patch_binding");
      }
    }
    entry.row->directdata = BKE_view_layer_base_find(&view, ob);
    if (!entry.row->directdata) {
      return decline("missing_base");
    }
  }
  if (changed.parent_uid) {
    if (!object_parent) {
      return decline("missing_parent");
    }
    /* An occurrence of the parent in a second collection would synthesize
     * another child. Leave that fan-out to the full builder. */
    if (rt.index && rt.index->objects.lookup_default(
            object_parent->store_elem->id->session_uid, nullptr) != object_parent)
    {
      return decline("parent_fanout");
    }
    parent = object_parent;
  }
  outliner_store_scrolling_position(&space, &region, &focus);
  outliner_storage_cleanup(&space);
  reset_leaf_rows(rt.tree);
  if (add) {
    Base *base = BKE_view_layer_base_find(&view, add);
    if (!base) {
      return decline("added_base");
    }
    TreeElement *row = rt.tree_display->add_id_element({.lb = &parent->subtree, .parent = parent},
                                                       &add->id);
    row->directdata = base;
    order.insert(delta, LeafHistory::Entry{added, row});
  }
  else {
    TreeElement *row = order[delta].row;
    TreeElement *data = row->subtree.first();
    if (row->parent != parent ||
        (changed.data_uid ? !data || data->next || data->idcode != ID_ME || !data->subtree.is_empty() :
                        data != nullptr))
    {
      return decline("removed_contents");
    }
    if (data) {
      data->store_elem->used = 0;
    }
    row->store_elem->used = 0;
    outliner_free_tree_element(row, &parent->subtree);
    order.remove(delta);
  }
  index_layers(*history, *root, *rt.tree.first());
  history->bases = bases;
  ++history->patches;
  rt.tree.first()->store_elem->flag &= ~TSE_CLOSED;
  return true;
}
