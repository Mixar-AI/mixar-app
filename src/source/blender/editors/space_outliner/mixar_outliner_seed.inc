/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Reuse only the allocation after a rebuild. Overwrite every entry, including
 * all wrapper addresses, before publishing. Each occurrence owns one slot. */
static void remember_leaves(SpaceOutliner &space, Scene &scene, ViewLayer &view,
                            std::shared_ptr<LeafHistory> history)
{
  auto &rt = *space.runtime;
  LayerCollection *root = view.layer_collections.first();
  if (!leaf_policy(space)) {
    return;
  }
  if (!root || !rt.index || !rt.tree.first()) {
    decline("missing_index");
    return;
  }
  if (!history) {
    history = std::make_shared<LeafHistory>();
  }
  history->view = view.name;
  history->scene = scene.id.session_uid;
  history->bases = view.object_bases_array().size();
  history->sort = space.sort_method;
  history->patches = 0;
  struct Job {
    const LayerCollection *layer;
    const CollectionObject *link;
    int64_t pos;
  };
  Vector<Job> objects;
  objects.reserve(rt.index->objects.size());
  Vector<std::pair<int64_t, LeafHistory::Input>> markers;
  int64_t count = 0;
  auto collect = [&](auto &self, LayerCollection &lc, LayerCollection *parent) -> bool {
    LeafHistory::Input marker;
    if (!layer_marker(marker, lc, parent)) {
      return false;
    }
    markers.append({count++, std::move(marker)});
    for (LayerCollection &child : lc.layer_collections) {
      if (!self(self, child, &lc)) {
        return false;
      }
    }
    for (const CollectionObject &link : lc.collection->gobject) {
      objects.append({&lc, &link, count++});
    }
    return true;
  };
  if (!collect(collect, *root, nullptr)) {
    return;
  }
  history->order.reserve(count + 64);
  history->order.resize(count);
  for (auto &[pos, marker] : markers) {
    history->order[pos] = {std::move(marker), nullptr};
  }

  const auto &index = rt.index->objects;
  std::atomic<bool> valid{true};
  threading::isolate_task([&] {
    threading::parallel_for(objects.index_range(), 512, [&](IndexRange range) {
      for (const Job &job : objects.as_span().slice(range)) {
        const auto &link = *job.link;
        LeafHistory::Input input;
        if (!leaf_input(*job.layer, *link.ob, input, nullptr)) {
          valid = false;
          return;
        }
        input.sort = link.sort_index;
        input.parent_sort = link.parented_sort_index;
        TreeElement *row = index.lookup_default(input.uid, nullptr);
        const bool multiple = row && row->previous_occurrence;
        /* Skip aliases and match the nearest collection of each real occurrence. */
        while (row) {
          TreeElement *ancestor = row->parent;
          while (ancestor && ancestor->idcode == ID_OB &&
                 ancestor->store_elem->type == TSE_SOME_ID)
          {
            ancestor = ancestor->parent;
          }
          if (!(row->flag & TE_CHILD_NOT_IN_COLLECTION) && ancestor &&
              (job.layer == root ? ancestor == rt.tree.first() : ancestor->directdata == job.layer))
          {
            break;
          }
          row = row->previous_occurrence;
        }
        if (!row) {
          valid = false;
          return;
        }
        history->order[job.pos] = {std::move(input), row, multiple};
      }
    });
  });
  if (!valid.load()) {
    decline("row_binding");
    return;
  }
  ChildReplay replay(space);
  for (const Job &job : objects) {
    auto &key = history->order[job.pos].input;
    if (!key.simple && !replay.capture(*job.link->ob, key)) {
      decline("child_binding");
      return;
    }
  }
  index_layers(*history, *root, *rt.tree.first());
  rt.leaves = std::move(history);
}
