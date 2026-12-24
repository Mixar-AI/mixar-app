/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <random>
#include <set>
#include <unordered_map>
#include <vector>

using uint = unsigned int;
template<typename T> struct Vector : std::vector<T> {
  bool contains(const T &t) const { return std::find(this->begin(),this->end(),t)!=this->end(); }
  void append(T t)
  {
    this->push_back(t);
  }
  bool is_empty() const
  {
    return this->empty();
  }
  T *first()
  {
    return is_empty() ? nullptr : &this->front();
  }
  T *last()
  {
    return is_empty() ? nullptr : &this->back();
  }
};
template<class K, class V> struct Map : std::unordered_map<K, V> {
  V *lookup_ptr(K k)
  {
    auto it = this->find(k);
    return it == this->end() ? nullptr : &it->second;
  }
  void add_overwrite(K k, V v)
  {
    (*this)[k] = std::move(v);
  }
  V &lookup_or_add(K k, V v)
  {
    return this->emplace(k, v).first->second;
  }
  V lookup_default(K k, V v) const
  {
    auto it = this->find(k);
    return it == this->end() ? v : it->second;
  }
};
template<class T> using ListBaseT = Vector<T>;
enum {
  TSE_SOME_ID,
  TSE_BONE,
  TSE_R_LAYER,
  TSE_GREASE_PENCIL_NODE,
  TE_ICONROW = 2,
  TE_ICONROW_MERGED = 4,
  TSE_EBONE,
  TSE_POSE_CHANNEL,
  TSE_STRIP,
  TSE_LAYER_COLLECTION,
  TSE_ACTIVE = 512,
  TSE_SELECTED = 2,
  TE_CHILD_NOT_IN_COLLECTION = 64,
  BASE_SELECTED = 1,
  ID_LI = 98,
  ID_OB = 99,
  SO_EXPAND_ON_FOCUS = 8,
  UI_UNIT_X = 20,
  UI_UNIT_Y = 20,
  OL_Y_OFFSET = 2
};
struct ID {
  uint session_uid;
  int type=ID_OB;
  int id_type() const{return type;}
};
struct Object {
  ID id;
};
struct Base {
  int flag;
  Object *object=nullptr;
};
struct TreeStoreElem {
  int type = 0;
  short flag = 0;
  ID *id = nullptr;
};
struct TreeElement {
  TreeElement *previous_occurrence = nullptr, *parent = nullptr, *next = nullptr;
  int row_index = 0, row_end = 0, ys = 0, xend = 0, xs = 0, flag = 0, idcode = 0;
  TreeStoreElem store;
  TreeStoreElem *store_elem = nullptr;
  Base *directdata = nullptr;
  ListBaseT<TreeElement> subtree;
};
#define TREESTORE(t) ((t)->store_elem)
#define TSELEM_OPEN(t, s) (!((t)->flag & 1))
#define ELEM(a, b, c, d) ((a) == (b) || (a) == (c) || (a) == (d))
struct Main {};
struct Scene {};
struct ViewLayer {
  Vector<Base *> bases;
  const Vector<Base *> &object_bases_array() const {return bases;}
};
struct Collection {};
struct LayerCollection {
  Collection *collection;
};
struct SyncSelectActiveData {
  Object *object;
  void *edit_bone, *pose_channel, *strip;
};
struct SyncSelectTypes {
  bool object = true, edit_bone = false, pose_bone = false, seq_strip = false, collection = false;
};
struct TreeViewContext {
  ViewLayer *view_layer;
  LayerCollection *layer_collection;
  Object *obact = nullptr;
};
int visits = 0;
template<typename T> T id_cast(ID *id)
{
  ++visits;
  return reinterpret_cast<T>(id);
}
void BKE_view_layer_synced_ensure(const Main &, const Scene *, ViewLayer *) {}
Base *BKE_view_layer_base_find(ViewLayer *, Object *)
{
  return nullptr;
}
bool outliner_is_collection_tree_element(TreeElement *t)
{
  return t->store.type == TSE_LAYER_COLLECTION;
}
Collection *outliner_collection_from_tree_element(TreeElement *)
{
  return nullptr;
}
void outliner_select_sync_from_edit_bone(...)
{
  assert(false);
}
void outliner_select_sync_from_pose_bone(...)
{
  assert(false);
}
void outliner_select_sync_from_strip(...)
{
  assert(false);
}
namespace tree_iterator {
template<class F> void all(ListBaseT<TreeElement> &tree, F fn)
{
  for (auto &te : tree) {
    fn(&te);
    all(te.subtree, fn);
  }
}
}  // namespace tree_iterator
struct Rect {
  float ymin, ymax;
};
struct View2D {
  Rect tot, cur, mask;
};
struct ARegion {
  View2D v2d;
};
bool BLI_rctf_isect_y(const Rect *r, int y)
{
  return y >= r->ymin && y <= r->ymax;
}
int BLI_rcti_size_y(const Rect *r)
{
  return r->ymax - r->ymin;
}
// INDEX
struct Runtime {
  ListBaseT<TreeElement> tree;
  std::unique_ptr<MixarTree> index;
};
struct SpaceOutliner {
  Runtime *runtime;
  int flag = 0;
};
enum {
  OUTLINER_SELECTION_LIMIT = 256,
  WM_OUTLINER_SYNC_SELECT_FROM_OBJECT = 1,
  SO_SYNC_SELECT = 2,
  TSE_CLOSED = 1
};
struct wmWindowManager {
  ID id;
  int outliner_sync_select_dirty = 0;
};
using bContext = wmWindowManager;
wmWindowManager *CTX_wm_manager(bContext *C)
{
  return C;
}
namespace tree_iterator {
template<class F> void all_open(SpaceOutliner &space, F fn)
{
  for (auto *row : space.runtime->index->rows)
    fn(row);
}
}  // namespace tree_iterator
void outliner_tree_dimensions(SpaceOutliner *space, int *, int *height)
{
  *height = int(space->runtime->index->rows.size()) * UI_UNIT_Y;
}
namespace ui {
struct Block {};
}  // namespace ui
enum eOLDrawState { OL_DRAWSEL_NONE, OL_DRAWSEL_NORMAL };
eOLDrawState tree_element_type_active_state_get(const TreeViewContext &,
                                                TreeElement *,
                                                TreeStoreElem *)
{
  return OL_DRAWSEL_NONE;
}
int slots = 0;
int tree_element_id_type_to_index(TreeElement *te)
{
  ++slots;
  return te->store.type == TSE_LAYER_COLLECTION ? 0 : 1 + int(te->store.id->session_uid % 2);
}
std::vector<int> counts;
TreeElement *representative = nullptr;
void outliner_draw_iconrow_doit(
    ui::Block *, TreeElement *te, int, int *x, int, float, eOLDrawState state, int count)
{
  counts.push_back(count);
  if (state == OL_DRAWSEL_NORMAL)
    representative = te;
  te->flag |= count > 1 ? TE_ICONROW_MERGED : TE_ICONROW;
  *x += 20;
  te->xend = *x;
}
// METHODS

void link(ListBaseT<TreeElement> &list, TreeElement *parent, MixarTree &idx, bool open)
{
  TreeElement *prev = nullptr;
  for (auto &te : list) {
    te.parent = parent;
    te.store_elem = &te.store;
    if (prev)
      prev->next = &te;
    prev = &te;
    te.row_index = idx.rows.size();
    if (open)
      idx.rows.append(&te);
    link(te.subtree, &te, idx, open && !(te.store.flag & 1));
    te.row_end = idx.rows.size();
  }
}
int main()
{
  std::mt19937 rng(4207);
  Main main;
  Scene scene;
  ViewLayer layers[2];
  int scene_id = 0, layer = 0, active = -1, filter = 0;
  Runtime rt;
  SpaceOutliner space{&rt};
  SyncSelectTypes types;
  struct Item {
    Object ob;
    Base bases[2][2]{};
    int group, name;
    bool alive = true;
  };
  std::vector<Item> items(30000);
  for (uint i = 0; i < items.size(); ++i)
    items[i] = {{i + 1}, {}, int(i % 8), int(i)};
  bool closed[8] = {};
  auto rebuild = [&](int count) {
    rt.index = std::make_unique<MixarTree>();
    rt.tree.clear();
    rt.tree.resize(8);
    auto &bases = layers[layer].bases;
    bases.clear();
    for (int i = 0; i < count; ++i) {
      Base &base = items[i].bases[scene_id][layer];
      base.object = &items[i].ob;
      if (items[i].alive)
        bases.append(&base);
    }
    std::vector<Item *> ordered;
    for (int i = 0; i < count; ++i)
      if (items[i].alive && (!filter || i % 3))
        ordered.push_back(&items[i]);
    std::stable_sort(
        ordered.begin(), ordered.end(), [](auto a, auto b) { return a->name < b->name; });
    for (int j = 0; j < 8; ++j)
      rt.tree[j].store = {TSE_LAYER_COLLECTION, short(closed[j]), nullptr};
    for (auto *item : ordered) {
      uint uid = item->ob.id.session_uid;
      for (int n = 0; n < (uid % 5 == 0 ? 3 : 1); ++n) {
        auto &row = rt.tree[(item->group + n) % 8].subtree.emplace_back();
        row.store.id = &item->ob.id;
        row.directdata = &item->bases[scene_id][layer];
        row.idcode = ID_OB;
        if (n == 2)
          row.flag = TE_CHILD_NOT_IN_COLLECTION;
      }
    }
    link(rt.tree, nullptr, *rt.index, true);
    mixar_index_objects(*rt.index, rt.tree);
  };
  // Coalescing, hidden spaces, overflow, untracked producers and managers.
  // Mixed object and layer collection slots, including repeated occurrences.
  {
    MixarTree idx;
    ListBaseT<TreeElement> tree;
    tree.resize(1);
    auto &owner = tree.front();
    owner.store.type = TSE_LAYER_COLLECTION;
    owner.subtree.resize(30001);
    for (int j = 0; j < 30000; ++j) {
      auto &row = owner.subtree[j];
      row.store.id = &items[j % 15000].ob.id;
      row.idcode = ID_OB;
      if (j < 2)
        row.flag = TE_ICONROW_MERGED;
    }
    owner.subtree.back().store.type = TSE_LAYER_COLLECTION;
    owner.subtree.back().flag = TE_ICONROW;
    link(tree, nullptr, idx, true);
    mixar_index_objects(idx, tree);
    int width = 0, x = 0;
    outliner_set_subtree_coords(&owner, width, &idx);
    slots = 0;
    TreeViewContext tvc{nullptr, nullptr, &items[12].ob};
    assert(mixar_merged_objects(&idx, &owner, tvc, nullptr, 100, &x, 0, 1, width));
    assert(slots <= 2 && width == 60 && representative == &owner.subtree[12]);
    assert((counts == std::vector<int>{1, 15000, 15000}));
    assert(!(owner.subtree[0].flag & TE_ICONROW_MERGED));
    tvc.obact = nullptr;
    assert(mixar_merged_objects(&idx, &owner, tvc, nullptr, 100, &x, 0, 1, width));
    assert(owner.subtree[0].flag & TE_ICONROW_MERGED);
    assert(!owner.subtree[12].xend);
  }
  rebuild(20);
  Runtime other;
  other.index = std::make_unique<MixarTree>();
  other.index->synced = rt.index->synced = true;
  SpaceOutliner hidden{&other, SO_SYNC_SELECT};
  space.flag = SO_SYNC_SELECT;
  bContext C{{42}};
  uint ids[257] = {2, 9, 6};
  ED_outliner_select_sync_delta(&C, ids, 2);
  ED_outliner_select_sync_delta(&C, ids + 2, 1);
  distribute_selection(space, C);
  distribute_selection(hidden, C);
  assert(rt.index->changes.size() == 3 && other.index->changes[2] == 6);
  ED_outliner_select_sync_delta(&C, ids, 257);
  distribute_selection(space, C);
  assert(!rt.index->synced && rt.index->changes.empty());
  C.outliner_sync_select_dirty = 0;
  ED_outliner_select_sync_delta(&C, ids, 1);
  changes.size = -1;
  ED_outliner_select_sync_delta(&C, ids, 1);
  distribute_selection(hidden, C);
  assert(!other.index->synced);
  other.index->synced = true;
  C.outliner_sync_select_dirty = 0;
  ED_outliner_select_sync_delta(&C, ids, 1);
  ++C.id.session_uid;
  distribute_selection(hidden, C);
  assert(!other.index->synced);
  replay_unreported();
  int deltas = 0;
  for (int step = 0; step < 5000; ++step) {
    int i = rng() % 128;
    Item &it = items[i];
    int op = step < 2 ? 0 : int(rng() % 18);
    bool reset = step == 0 || step == 2 || op >= 10;
    if (op < 10) {
      it.bases[scene_id][layer].flag = op < 5;
      if (op % 3 == 0)
        active = i;
    }
    else if (op == 10)
      it.alive = true;
    else if (op == 11) {
      it.alive = false;
      if (active == i)
        active = -1;
    }
    else if (op == 12)
      it.name = rng() % 256;
    else if (op == 13)
      it.group = rng() % 8;
    else if (op == 14)
      closed[it.group] = !closed[it.group];
    else if (op == 15)
      filter ^= 1;
    else if (op == 16)
      scene_id ^= 1;
    else
      layer ^= 1;
    if (reset)
      rebuild(step == 0 ? 30000 : 128);
    auto &idx = *rt.index;
    idx.changes.append(it.ob.id.session_uid);
    ViewLayer *vl = &layers[layer];
    SyncSelectActiveData data{active < 0 ? nullptr : &items[active].ob};
    std::vector<short> before, after;
    tree_iterator::all(rt.tree, [&](auto t) { before.push_back(t->store.flag); });
    bool reveal = false;
    short code = 0;
    visits = 0;
    if (reset) {
      outliner_sync_selection_to_outliner(vl, nullptr, &rt.tree, &data, &types, &reveal, code);
      mixar_snapshot_bases(idx, *vl);
    }
    else {
      assert(mixar_check_bases(idx, *vl));
      reveal = mixar_sync_objects(idx, vl, data.object);
      assert(visits <= 9);
      ++deltas;
    }
    idx.changes.clear();
    idx.active = data.object ? data.object->id.session_uid : 0;
    tree_iterator::all(rt.tree, [&](auto t) {
      after.push_back(t->store.flag);
      t->store.flag = before[after.size() - 1];
    });
    bool reference = false;
    short ref_code = 0;
    visits = 0;
    upstream_sync(
        main, &scene, vl, nullptr, &space, &rt.tree, &data, &types, &reference, ref_code);
    if (step == 1)
      assert(visits > 30000);
    assert(reference == reveal);
    TreeElement *target = nullptr;
    size_t j = 0;
    tree_iterator::all(rt.tree, [&](auto t) {
      assert(t->store.flag == after[j++]);
      if (t->store.flag & TSE_ACTIVE && !(t->flag & TE_CHILD_NOT_IN_COLLECTION))
        target = t;
    });
    assert(target == mixar_reveal_target(idx, idx.active));
    idx.sliced = true;
    ARegion region{{{0, 0}, {-220, -20}, {0, 199}}};
    ARegion ref = region;
    assert(mixar_scroll(&space, &region, ID_OB));
    outliner_scroll_to_active(&space, &ref, ID_OB);
    assert(region.v2d.cur.ymin == ref.v2d.cur.ymin && region.v2d.cur.ymax == ref.v2d.cur.ymax);
    idx.first = int(rng() % idx.rows.size());
    idx.end = std::min(int(idx.rows.size()), idx.first + 20);
    int shown = 0;
    for (auto &group : mixar_siblings(&space, rt.tree)) {
      if (group.row_index >= idx.first)
        ++shown;
      if (group.store.flag & 1)
        continue;
      for (auto &row : mixar_siblings(&space, group.subtree)) {
        assert(row.row_index >= idx.first && row.row_index < idx.end);
        ++shown;
      }
    }
    assert(shown == idx.end - idx.first);
  }
  assert(deltas > 2400);
  // Deliberately omit a changed UID and check that verification repairs flags.
  filter = 0;
  items[0].alive = true;
  items[0].bases[scene_id][layer].flag = BASE_SELECTED;
  rebuild(1);
  short code = 0;
  TreeViewContext tvc{&layers[layer], nullptr};
  SyncSelectActiveData data{};
  mixar_verify_delta(tvc, space, data, types, code);
  assert(!rt.index->simple);
  assert(rt.index->objects.at(1)->store.flag & TSE_SELECTED);
}
