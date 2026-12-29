/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

void mixar_index_objects(MixarTree &idx, ListBaseT<TreeElement> &tree)
{
  for (TreeElement &te : tree) {
    TreeStoreElem *store = TREESTORE(&te);
    idx.library_rows |= store->type == TSE_SOME_ID && te.idcode == ID_LI;
    if (store->type == TSE_SOME_ID && te.idcode == ID_OB && store->id) {
      const uint uid = store->id->session_uid;
      TreeElement *&head = idx.objects.lookup_or_add(uid, nullptr);
      te.previous_occurrence = head;
      head = &te;
      idx.simple &= uid != 0;
    }
    else if (ELEM(store->type, TSE_EBONE, TSE_POSE_CHANNEL, TSE_STRIP)) {
      /* These retain independent active flags even on object-only sync. */
      idx.simple = false;
    }
    mixar_index_objects(idx, te.subtree);
  }
}

/* Not all writers tag Outliner sync. Compare the live, synchronized layer
 * with the previous sync, including bases with no visible row. Only reported
 * selection toggles may differ. Never retain or dereference old Base pointers.
 * A failed check is immediately followed by a full sync and a fresh snapshot. */
static bool mixar_check_bases(MixarTree &idx, const ViewLayer &layer)
{
  const auto &bases = layer.object_bases_array();
  if (bases.size() != idx.bases.size()) {
    return false;
  }
  for (int64_t i = 0; i < bases.size(); ++i) {
    const Base &base = *bases[i];
    auto &previous = idx.bases[i];
    if (previous.uid != base.object->id.session_uid) {
      return false;
    }
    const short flags = short(base.flag);
    if (previous.flags != flags) {
      if ((previous.flags ^ flags) != BASE_SELECTED || !idx.changes.contains(previous.uid)) {
        return false;
      }
      previous.flags = flags;
    }
  }
  return true;
}

static void mixar_snapshot_bases(MixarTree &idx, const ViewLayer &layer)
{
  const auto &bases = layer.object_bases_array();
  idx.bases.clear();
  idx.bases.reserve(bases.size());
  for (const Base *base : bases) {
    idx.bases.append({base->object->id.session_uid, short(base->flag)});
  }
}

static bool mixar_sync_objects(MixarTree &idx, ViewLayer *layer, Object *active)
{
  bool reveal = false;
  const uint current = active ? active->id.session_uid : 0;
  idx.changes.append(idx.active);
  idx.changes.append(current);
  for (const uint uid : idx.changes) {
    for (TreeElement *te = idx.objects.lookup_default(uid, nullptr); te;
         te = te->previous_occurrence)
    {
      TreeStoreElem *store = TREESTORE(te);
      constexpr int mask = TSE_ACTIVE | TSE_SELECTED;
      const bool was_active = (store->flag & mask) == mask;
      outliner_select_sync_from_object(layer, active, te, store);
      reveal |= !was_active && (store->flag & mask) == mask;
    }
  }
  return reveal;
}

/* Run the reference from the identical pre-sync state. Leave its result
 * installed even on a mismatch. Disabled verification does no tree walk. */
static bool mixar_verify_delta(const TreeViewContext &tvc,
                               SpaceOutliner &space,
                               SyncSelectActiveData &data,
                               const SyncSelectTypes &types,
                               short &code)
{
  struct Entry {
    TreeStoreElem *store;
    short before, after;
  };
  Vector<Entry> entries;
  tree_iterator::all(space.runtime->tree, [&](TreeElement *te) {
    TreeStoreElem *store = TREESTORE(te);
    entries.append(Entry{store, short(store->flag), 0});
  });
  const bool delta = mixar_sync_objects(*space.runtime->index, tvc.view_layer, data.object);
  for (Entry &e : entries) {
    e.after = e.store->flag;
  }
  for (Entry &e : entries) {
    e.store->flag = decltype(e.store->flag)(e.before);
  }
  bool full = false;
  outliner_sync_selection_to_outliner(
      tvc.view_layer, tvc.layer_collection, &space.runtime->tree, &data, &types, &full, code);
  bool mismatch = delta != full || (delta && code != ID_OB);
  TreeElement *last = nullptr;
  tree_iterator::all(space.runtime->tree, [&](TreeElement *te) {
    if ((TREESTORE(te)->flag & TSE_ACTIVE) && !(te->flag & TE_CHILD_NOT_IN_COLLECTION)) {
      last = te;
    }
  });
  for (const Entry &e : entries) {
    mismatch |= e.store->flag != e.after;
  }
  auto &idx = *space.runtime->index;
  if (full && data.object) {
    mismatch |= last != mixar_reveal_target(idx, data.object->id.session_uid);
  }
  static uint checks = 0;
  if (++checks == 1 || checks % 100 == 0) {
    fprintf(
        stderr, "MIXAR_OUTLINER_VERIFY checks=%u rows=%lld\n", checks, (long long)entries.size());
  }
  if (mismatch) {
    fprintf(stderr,
            "MIXAR_OUTLINER_VERIFY mismatch rows=%lld changes=%lld\n",
            (long long)entries.size(),
            (long long)idx.changes.size());
    idx.simple = false;
  }
  return full;
}
