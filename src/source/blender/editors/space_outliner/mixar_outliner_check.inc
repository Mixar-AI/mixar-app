/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Preorder markers and postorder ranges identify even empty collections
 * and repeated occurrences. Only the wrappers belong to this cache. */
static void index_layers(LeafHistory &history, LayerCollection &root, TreeElement &tree)
{
  /* Resolve the current bindings in one tree walk. A search from the
   * root for each collection would revisit every preceding object. */
  Map<const void *, TreeElement *> rows;
  auto collect = [&](auto &self, TreeElement &row) -> void {
    for (TreeElement &child : row.subtree) {
      if (child.store_elem->type == TSE_LAYER_COLLECTION) {
        rows.add(child.directdata, &child);
        self(self, child);
      }
    }
  };
  collect(collect, tree);
  history.layers.clear();
  int64_t cursor = 0;
  auto visit = [&](auto &self, LayerCollection &lc) -> void {
    const int64_t marker = cursor++;
    for (LayerCollection &child : lc.layer_collections) {
      self(self, child);
    }
    const int64_t begin = cursor;
    while (cursor < history.order.size() && history.order[cursor].input.layer == &lc) {
      ++cursor;
    }
    history.layers.append({&lc == &root ? &tree : rows.lookup_default(&lc, nullptr), marker, begin, cursor});
  };
  visit(visit, root);
}

static bool bind_id(AbstractTreeDisplay &display, TreeElement *row, ID &id)
{
  if (!row || row->store_elem->type != TSE_SOME_ID || row->store_elem->id != &id ||
      (row->flag & (TE_DRAGGING | TE_FREE_NAME)))
  {
    return false;
  }
  /* The name field is inline on these IDs. The address is only a test
   * for whether the C++ reference needs replacing, never an identity. */
  if (row->name != id.name + 2) {
    row->abstract_element = TreeElementID::create_from_id(*row, id);
    display.attach(row->abstract_element);
  }
  return true;
}

static bool bind_mesh(AbstractTreeDisplay &display, TreeElement &row, Object &ob)
{
  Mesh &mesh = *reinterpret_cast<Mesh *>(ob.data);
  TreeElement *data = row.subtree.first();
  return bind_id(display, &row, ob.id) && bind_id(display, data, mesh.id) &&
         (!mesh.totcol || !mesh.mat[0] || bind_id(display, data->subtree.first(), mesh.mat[0]->id));
}

static bool same_layers(LeafHistory &history, LayerCollection &root, ViewLayer &view,
                        SpaceOutliner &space, Scene &scene)
{
  auto &rt = *space.runtime;
  /* Compare names at the actual occurrences below. Names of IDs outside
   * the display have no bearing on its sort order or child labels. */
  auto &display = *rt.tree_display;
  int64_t cursor = 0, index = 0;
  Array<LayerCollection *> layers(history.layers.size());
  auto visit = [&](auto &self, LayerCollection &lc, LayerCollection *parent) -> bool {
    const int64_t at = cursor++;
    for (LayerCollection &child : lc.layer_collections) {
      if (!self(self, child, &lc)) {
        return false;
      }
    }
    if (index >= history.layers.size()) {
      return false;
    }
    layers[index] = &lc;
    const auto &span = history.layers[index++];
    auto &key = history.order[span.marker].input;
    if (!span.row || span.marker != at || span.begin != cursor ||
        key.parent_uid != (parent ? parent->collection->id.session_uid : 0) ||
        key.data_uid != lc.collection->id.session_uid || (lc.flag & LAYER_COLLECTION_EXCLUDE) ||
        key.name != lc.collection->id.name || (span.row->flag & (TE_DRAGGING | TE_FREE_NAME)))
    {
      return false;
    }
    if (parent) {
      const auto *link = BKE_collection_child_find(parent->collection, lc.collection);
      if (!link || link->sort_index != key.sort || span.row->store_elem->id != &lc.collection->id) {
        return false;
      }
      span.row->abstract_element = std::make_unique<TreeElementLayerCollection>(*span.row, lc);
      display.attach(span.row->abstract_element);
    }
    else if (span.row->store_elem->id != &scene.id) {
      return false;
    }
    key.layer = &lc;
    cursor = span.end;
    return true;
  };
  if (!visit(visit, root, nullptr) || index != history.layers.size()) {
    return decline("layer_order");
  }

  /* Populate the lazy lookup before concurrent reads. The real rows of
   * each layer are disjoint. Serial replay handles all other expansions. */
  if (Base *first = view.object_bases.first()) {
    BKE_view_layer_base_find(&view, first->object);
  }
  std::atomic<bool> valid{true};
  Array<Vector<std::pair<int64_t, const CollectionObject *>>> pending(history.layers.size());
  threading::isolate_task([&] {
    threading::parallel_for(history.layers.index_range(), 4, [&](IndexRange range) {
      for (const int64_t i : range) {
        if (!valid.load(std::memory_order_relaxed)) {
          return;
        }
        const auto &span = history.layers[i];
        int64_t pos = span.begin;
        for (const CollectionObject &link : layers[i]->collection->gobject) {
          if (pos == span.end) {
            valid = false;
            return;
          }
          auto &entry = history.order[pos++];
          auto &key = entry.input;
          Object &ob = *link.ob;
          Base *base = BKE_view_layer_base_find(&view, &ob);
          if (!base || !entry.row || entry.row->store_elem->id != &ob.id ||
              key.uid != ob.id.session_uid || key.sort != link.sort_index ||
              key.parent_sort != link.parented_sort_index ||
              key.parent_uid != (ob.parent ? ob.parent->id.session_uid : 0) ||
              key.name != ob.id.name || key.type != ob.type ||
              key.library_uid != (ob.id.lib ? ob.id.lib->id.session_uid : 0) ||
              key.overridden != bool(ob.id.override_library))
          {
            valid = false;
            return;
          }
          if (key.simple) {
            if (!same_mesh(key, ob) || !bind_mesh(display, *entry.row, ob)) {
              valid = false;
              return;
            }
          }
          else {
            pending[i].append({pos - 1, &link});
          }
          key.layer = layers[i];
          entry.row->directdata = base;
        }
        if (pos != span.end) {
          valid = false;
          return;
        }
      }
    });
  });
  if (!valid.load()) {
    return decline("member_changed");
  }
  ChildReplay replay(space);
  for (const int64_t i : history.layers.index_range()) {
    for (const auto &[pos, link] : pending[i]) {
      auto &entry = history.order[pos];
      LeafHistory::Input current;
      current.sort = link->sort_index;
      current.parent_sort = link->parented_sort_index;
      if (!leaf_input(*layers[i], *link->ob, current, &replay, entry.row) ||
          !(current == entry.input))
      {
        return decline("children_changed");
      }
      entry.row->directdata = BKE_view_layer_base_find(&view, link->ob);
    }
  }
  if (rt.rebind) {
    for (const auto &entry : history.order) {
      if (!entry.multiple) {
        continue;
      }
      auto *ob = static_cast<Base *>(entry.row->directdata)->object;
      for (TreeElement *row = rt.index->objects.lookup_default(entry.input.uid, nullptr);
           row; row = row->previous_occurrence)
      {
        if ((row->flag & TE_CHILD_NOT_IN_COLLECTION) && !bind_id(display, row, ob->id)) {
          return decline("alias");
        }
      }
    }
    rt.index->invalidate_layout();
    rt.index->synced = false;
    rt.index->icon_layer = nullptr;
    rt.index->groups.clear();
  }
  rt.index->layer = &view;
  return true;
}
