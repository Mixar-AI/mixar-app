/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* No dereference of an old row after rebuilding. Compare depth and
 * occurrence order, persistent bindings, payloads and display state. */
struct RetainedRow {
  uintptr_t store, id, binding;
  int depth, type, code, index, flags;
  std::string name;
  bool outside;
  bool operator==(const RetainedRow &) const = default;
};

static void retained_rows(const ListBaseT<TreeElement> &tree, Vector<RetainedRow> &rows, int depth)
{
  for (const TreeElement &te : tree) {
    const TreeStoreElem &store = *te.store_elem;
    rows.append({uintptr_t(&store), uintptr_t(store.id), uintptr_t(te.directdata),
                 depth, int(store.type), te.idcode, te.index, int(store.flag),
                 te.name ? te.name : "", bool(te.flag & TE_CHILD_NOT_IN_COLLECTION)});
    retained_rows(te.subtree, rows, depth + 1);
  }
}

static bool compare_retained(Span<RetainedRow> before, Span<RetainedRow> after)
{
  for (int64_t i = 0; i < std::min(before.size(), after.size()); ++i) {
    const auto &a = before[i];
    const auto &b = after[i];
    if (a != b) {
      std::fprintf(stderr,
                   "OUTLINER_DIFFERENCE row=%lld type=%d/%d code=%d/%d depth=%d/%d "
                   "index=%d/%d flags=%d/%d store=%d id=%d payload=%d name=%d outside=%d\n",
                   static_cast<long long>(i), a.type, b.type, a.code, b.code, a.depth, b.depth,
                   a.index, b.index, a.flags, b.flags, a.store != b.store, a.id != b.id,
                   a.binding != b.binding, a.name != b.name, a.outside != b.outside);
      return false;
    }
  }
  return before.size() == after.size();
}

/* The full builder consumes persistent occurrences and writes flags. Clone
 * them in pool order and translate their addresses back for comparison.
 * A successful check must leave the live arena, hash, index and patch
 * history intact for the next change. A mismatch falls through to rebuild. */
static bool verify_tree(Main &main, WorkSpace &workspace, Scene &scene,
                        ViewLayer &view, SpaceOutliner &live, const char *kind)
{
  const char *mode = std::getenv("MIXAR_OUTLINER_VERIFY");
  if (!mode || !STREQ(mode, "1")) {
    return true;
  }
  Vector<RetainedRow> before, after;
  retained_rows(live.runtime->tree, before, 0);
  SpaceOutliner_Runtime runtime;
  SpaceOutliner copy = live;
  copy.runtime = &runtime;
  copy.treestore = BLI_mempool_create(
      sizeof(TreeStoreElem), BLI_mempool_len(live.treestore), 512, BLI_MEMPOOL_ALLOW_ITER);
  Map<uintptr_t, uintptr_t> origin;
  BLI_mempool_iter iter;
  BLI_mempool_iternew(live.treestore, &iter);
  while (auto *item = static_cast<TreeStoreElem *>(BLI_mempool_iterstep(&iter))) {
    auto *clone = static_cast<TreeStoreElem *>(BLI_mempool_alloc(copy.treestore));
    *clone = *item;
    clone->used = 0;
    origin.add_new(uintptr_t(clone), uintptr_t(item));
  }
  /* Filling a hash leaves the cursor at the last occurrence. A normal
   * full rebuild clears it before matching repeated material users. */
  runtime.tree_hash = treehash::TreeHash::create_from_treestore(*copy.treestore);
  runtime.tree_hash->clear_used();
  runtime.tree_display = AbstractTreeDisplay::create_from_display_mode(copy.outlinevis, copy);
  TreeSourceData source{main, workspace, scene, view};
  runtime.tree = ListBaseT<TreeElement>{runtime.tree_display->build_tree(source)};
  finish_tree(&main, &scene, &view, &copy);
  retained_rows(runtime.tree, after, 0);
  for (auto &row : after) {
    row.store = origin.lookup_default(row.store, 0);
  }
  const bool equal = compare_retained(before, after);
  std::fprintf(stderr, "MIXAR_OUTLINER_%s rows=%lld patches=%d\n", kind,
               static_cast<long long>(before.size()), live.runtime->leaves ? live.runtime->leaves->patches : 0);
  std::fprintf(stderr, "MIXAR_OUTLINER_RETAIN result=%s rows=%lld\n",
               equal ? "ok" : "mismatch", static_cast<long long>(after.size()));
  runtime.index.reset();
  outliner_free_tree(&runtime.tree);
  runtime.tree_display.reset();
  runtime.tree_hash.reset();
  BLI_mempool_destroy(copy.treestore);
  return equal;
}
