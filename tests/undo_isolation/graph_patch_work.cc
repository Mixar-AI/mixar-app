/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Exercise the production diff on opaque identities, including already-dead originals. */
#include "graph_patch_diff.hh"

#include <algorithm>
#include <cassert>
#include <cstring>
#include <random>
#include <unordered_map>
#include <utility>
#include <vector>

using namespace blender::deg::patch;
template<class T> struct Vector : std::vector<T> {
  void append(T value)
  {
    this->push_back(value);
  }
  bool is_empty() const
  {
    return this->empty();
  }
};

struct Row {
  int id;
  Shape shape;
  int node = 0, flags = 0, base = -1, old_base = -1;
  CopyState copy = CopyState::Expanded;
};

struct Snapshot {
  Vector<Row> rows;
  Vector<int> slots;
  int layer = 1;
  int64_t operations = 64;
  std::unordered_map<int, size_t> index;
  int visits = 0;
  bool timed_out = false;
  bool expired() const
  {
    return timed_out;
  }

  Row &add(int id, Kind kind, bool bound = false)
  {
    index.emplace(id, rows.size());
    operations += 32;
    rows.append({id, {uint32_t(id), kind}, bound ? id : 0, bound ? -id : 0});
    return rows.back();
  }
  Row *find(int id)
  {
    ++visits;
    auto it = index.find(id);
    return it == index.end() ? nullptr : &rows[it->second];
  }
};
struct Plan {
  int replacements = 0;
  int mode_changes = 0;
  const Row *culprit = nullptr;
  Vector<const Row *> removed, membership_changes;
  Vector<Row *> added;
};

void rejection(const Snapshot &old, Snapshot next, const char *reason)
{
  Plan plan;
  const char *error = difference(old, next, plan);
  assert(error && std::strcmp(reason, error) == 0);
}

static void test_memberships()
{
  using Pair = std::pair<int, int>;
  struct Memberships {
    std::vector<Pair> memberships, extra_deep, children, hierarchy;
  };
  Memberships members{{{1, 2}}, {{1, 2}}, {{2, 3}, {2, 3}, {2, 3}}, {{3, 2}, {3, 2}}};
  CollectionCounts object, child;
  auto count = [&](int sign, bool retained) {
    bool seen = false;
    count_secondary(
        members,
        sign,
        [&](Pair pair) -> CollectionCounts * {
          assert(pair.second == 2);
          return pair.first == 1 ? &object : retained ? &child : nullptr;
        },
        [&](Pair) { return !std::exchange(seen, true); });
  };
  count(1, true);
  assert(object.member == 2 && object.geometry == 1);
  assert(child.hierarchy == 1 && child.geometry == 3);
  members.children.pop_back();
  members.hierarchy.pop_back();
  members.extra_deep.clear();
  count(-1, true);
  assert(child.hierarchy == 0 && child.geometry == 1);
  assert(object.member == 1 && object.geometry == 1);
  count(-1, false);
  assert(child.geometry == 1 && child.hierarchy == 0 && object.member == 0);
}

int main()
{
  test_memberships();
  for (Kind kind : {Kind::Object, Kind::Opaque}) {
    for (uint32_t mode : {0u, 1u, 2u}) {
      Snapshot old, next;
      auto &before = old.add(1, kind, true);
      auto &after = next.add(1, kind);
      before.shape.mode = 1;
      after.shape.mode = mode;
      before.shape.locked = after.shape.locked = true;
      Plan plan;
      assert(!difference(old, next, plan));
      assert(plan.mode_changes == int(mode != 1));
      assert(plan.added.empty() && plan.removed.empty());
      assert(after.shape.mode == mode && after.node == before.node);
      after.shape.parent = &old;
      rejection(old, next, "dependency");
    }
  }
  const PropertyPath platform{nullptr, "dt_platform", 1, -1};
  const PropertyPath part{&platform, "parts", 2, 4}, other{&platform, "parts", 2, 5};
  const PropertyPath link{&part, "collection", 3, -1}, renamed{&part, "peer", 3, -1};
  auto record = [&](PropertyPath path, const void *target, uint32_t uid) {
    std::string bytes;
    path.link(bytes, target, uid);
    return bytes;
  };
  auto first = record(link, &part, 10);
  auto second = record({&other, "collection", 3, -1}, &part, 10);
  assert(first != second && first + second != second + first);
  assert(first != record(renamed, &part, 10));
  assert(first != record(link, &part, 11));
  assert(first != record(link, &other, 10));
  Limit limit{100000, 1000};
  Window window;
  const char *policy = nullptr;
  assert(window.allowance(1000, false, false, policy) == 200);
  assert(window.allowance(20, false, false, policy) == 10);
  assert(window.allowance(.1, true, false, policy) == 2);
  assert(window.allowance(.1, true, true, policy) == 0);
  assert(window.allowance(1000, true, false, policy) == 1000);
  for (int i = 0; i < 50; ++i) {
    double spent = window.allowance(1000, false, false, policy) / 1000;
    double total = spent;
    for (double f : window.fractions)
      total += f;
    assert(total < .30);
    window.record(spent);
    assert(window.allowance(1000, true, true, policy) == 0 && !std::strcmp(policy, "verify"));
  }
  for (int i = 0; i < 9; ++i)
    window.record(0);
  assert(window.allowance(1000, true, false, policy) == 1000);
  window.record(.5);
  window.certified_ms = 30;
  assert(window.allowance(1000, true, false, policy) == 60);
  assert(!std::strcmp(policy, "recovery"));
  assert(window.allowance(40, true, false, policy) == 40);
  assert(window.allowance(1000, false, false, policy) == 0);
  assert(limit.reuse(100001, true, true));
  assert(!limit.reuse(100001, true, false));
  assert(!limit.reuse(100001, false, true));
  assert(!limit.reuse(50000, true, true));
  assert(!limit.reuse(200000, true, true));
  Snapshot old, next;
  for (Snapshot *s : {&old, &next}) {
    const bool before = s == &old;
    s->add(1, Kind::Root, before);
    s->add(2, Kind::Collection, before);
    s->add(3, Kind::Mesh, before).shape.count = 3;
    s->slots = {{4, 0, 4}};
    s->add(4, Kind::Material, before);
    s->add(5, Kind::Object, before).base = 0;
  }
  old.rows.back().copy = CopyState::Invalid;
  rejection(old, next, "evaluation_state");
  old.rows.back().copy = CopyState::Clean;
  Snapshot unchanged = next;
  Plan empty;
  assert(!difference(old, unchanged, empty) && empty.added.empty() && empty.removed.empty());
  assert(unchanged.rows.back().copy == CopyState::Clean && unchanged.visits == 0);
  auto replaced = [&](Snapshot after, int id) {
    Plan p;
    assert(!difference(old, after, p));
    assert(p.removed.size() == 1 && p.removed.front()->id == id);
    assert(!after.find(id)->node && p.added.front()->id == id);
    assert(after.find(id)->copy != CopyState::Clean);
  };
  auto first_user = next;
  first_user.find(3)->shape.mesh_user = true;
  replaced(first_user, 3);
  first_user.find(3)->shape.locked = true;
  rejection(old, first_user, "builder_inputs");
  auto empty_collection = next;
  empty_collection.add(6, Kind::Collection);
  Plan create;
  assert(!difference(old, empty_collection, create) && create.added.size() == 1);
  auto hidden = next;
  hidden.rows[1].shape.visible = false;
  replaced(hidden, 2);
  /* Shared data -> two users -> child, with duplicate edges and a back edge.
   * Insertion order is candidate order, independent of closure traversal. */
  Snapshot prior, after;
  for (int i = 1; i <= 50; ++i) {
    auto kind = i == 4 ? Kind::Mesh : Kind::Object;
    prior.add(i, kind, true);
    after.add(i, kind);
  }
  after.find(4)->shape.count = 1;
  after.slots.append(7);
  auto visit = [](const Row *r, auto queue) -> const char * {
    if (r->id == 4 && (!queue(3) || !queue(2) || !queue(3)))
      return "live_consumer";
    if (r->id == 3 && (!queue(1) || !queue(4)))
      return "live_consumer";
    return nullptr;
  };
  for (bool locked : {false, true}) {
    auto candidate = after;
    Plan p;
    prior.find(1)->shape.locked = candidate.find(1)->shape.locked = locked;
    assert(!difference(prior, candidate, p));
    const char *error = follow_consumers(prior, candidate, p, visit);
    if (locked) {
      assert(error && !strcmp(error, "live_consumer") && p.culprit->id == 1);
    }
    else {
      assert(!error && p.replacements == 4 && p.removed.size() == 4 && p.added.size() == 4);
      for (int i = 0; i < 4; ++i)
        assert(p.added[i]->id == i + 1);
    }
  }
  /* Adding or losing keys retires the mesh and all its users. The key's
   * back-reference may never be reassigned to another mesh in place. */
  Snapshot plain, keyed;
  for (Snapshot *s : {&plain, &keyed}) {
    s->add(1, Kind::Mesh, true);
    s->add(2, Kind::Object, true).shape.data = &plain;
    s->add(3, Kind::Object, true).shape.data = &plain;
    s->add(4, Kind::Opaque, true);
  }
  keyed.find(1)->shape.data = &keyed;
  keyed.add(5, Kind::Key, true).shape.data = &plain;
  auto key_users = [](const Row *r, auto queue) -> const char * {
    return r->id == 1 && (!queue(2) || !queue(3)) ? "live_consumer" : nullptr;
  };
  for (bool adding : {true, false}) {
    Snapshot &before = adding ? plain : keyed;
    Snapshot candidate = adding ? keyed : plain;
    for (Row &r : candidate.rows)
      r.node = r.flags = 0;
    Plan p;
    assert(!difference(before, candidate, p));
    assert(!follow_consumers(before, candidate, p, key_users));
    assert(p.replacements == 3 && p.added.size() == (adding ? 4 : 3));
    assert(p.removed.size() == (adding ? 3 : 4) && candidate.find(4)->node == 4);
  }
  auto wrong_owner = keyed;
  wrong_owner.find(5)->shape.data = &keyed;
  rejection(keyed, wrong_owner, "dependency");

  next.add(6, Kind::Object).base = 1;
  auto mixed = next;
  mixed.rows[4].shape.parent = &old;
  replaced(mixed, 5);
  mixed = next;
  mixed.rows[4].shape.data = &next;
  replaced(mixed, 5);
  for (bool deep : {false, true}) {
    mixed = unchanged;
    (deep ? mixed.rows[4].shape.deep : mixed.rows[4].shape.collection) = &next;
    mixed.rows[1].shape.expanded = deep;
    Plan edges;
    assert(!difference(old, mixed, edges));
    assert(edges.added.empty() && edges.removed.empty());
    assert(edges.membership_changes.size() == 1 && edges.membership_changes[0]->id == 5);
  }
  mixed = next;
  mixed.add(7, Kind::Action);
  Plan paste;
  assert(!difference(old, mixed, paste));
  assert(paste.added.size() == 2 && paste.added.back()->id == 7);
  mixed.find(6)->node = 6;
  mixed.rows.back().node = 7;
  Plan undo;
  Snapshot prior_paste = next;
  assert(!difference(mixed, prior_paste, undo));
  assert(undo.removed.size() == 1 && undo.removed[0]->id == 7);
  mixed = next;
  mixed.rows[4].shape.visible = false;
  replaced(mixed, 5);
  mixed = next;
  mixed.slots[1] = 4;
  replaced(mixed, 3);
  mixed = next;
  mixed.rows[4].shape.uid++;
  rejection(old, mixed, "identity");
  mixed = next;
  mixed.layer++;
  rejection(old, mixed, "layer");
  mixed = next;
  mixed.add(7, Kind::Opaque);
  rejection(old, mixed, "root_added");
  for (bool insert : {true, false}) {
    Snapshot smaller, larger;
    smaller.add(1, Kind::Root, insert);
    smaller.add(4, Kind::Opaque, insert);
    larger.add(1, Kind::Root, !insert);
    larger.add(2, Kind::Opaque, !insert).shape.unit = true;
    larger.add(3, Kind::Opaque, !insert).shape.unit = true;
    larger.add(4, Kind::Opaque, !insert);
    Snapshot &before = insert ? smaller : larger, &after = insert ? larger : smaller;
    Plan units;
    assert(!difference(before, after, units));
    assert(units.added.size() == (insert ? 2u : 0u));
    assert(units.removed.size() == (insert ? 0u : 2u));
    assert(after.find(4)->node == 4);
    larger.find(3)->shape.unit = false;
    rejection(before, after, insert ? "root_added" : "root_removed");
  }
  mixed = next;
  {
    Snapshot crowded, retained;
    crowded.add(1, Kind::Root, true);
    retained.add(1, Kind::Root);
    for (int id = 2; id < 1302; ++id)
      crowded.add(id, Kind::Opaque, true).shape.retire = true;
    for (int id = 1302; id < 1322; ++id)
      crowded.add(id, Kind::Collection, true);
    crowded.operations = 3000;
    Plan detach;
    assert(!difference(crowded, retained, detach));
    assert(detach.removed.size() == 1320 && detach.added.is_empty());
    auto reverse = crowded;
    for (auto &row : reverse.rows)
      row.node = 0;
    rejection(retained, reverse, "root_added");
    crowded.find(27)->shape.retire = false;
    rejection(crowded, retained, "root_removed");
  }
  mixed.index.erase(1);
  mixed.rows.erase(mixed.rows.begin());
  for (auto &[id, pos] : mixed.index)
    --pos;
  rejection(old, mixed, "root_removed");
  mixed = next;
  mixed.index.erase(5);
  mixed.rows.erase(mixed.rows.begin() + 4);
  mixed.index[6] = 4;
  mixed.rows[4].shape.uid = 5;
  rejection(old, mixed, "relocated");
  mixed = next;
  for (int i = 7; i < 150; i++) {
    mixed.add(i, Kind::Object);
  }
  rejection(old, mixed, "batch_cost");
  mixed = next;
  mixed.rows[4].shape.locked = true;
  rejection(old, mixed, "builder_inputs");
  mixed = next;
  mixed.rows[4].base = -1;
  replaced(mixed, 5);
  mixed = next;
  mixed.rows[4].shape.attributes++;
  rejection(old, mixed, "builder_inputs");
  Snapshot full, smaller;
  for (int i = 1; i <= 30000; i++) {
    full.add(i, Kind::Object, true);
    if (i > 1000)
      smaller.add(i, Kind::Object);
  }
  Snapshot cancelled = smaller;
  cancelled.timed_out = true;
  Plan stopped;
  assert(std::strcmp(difference(full, cancelled, stopped), "budget") == 0);
  assert(cancelled.visits < 512);

  /* An opaque reference locks its parent, while a new child remains a sink. */
  Snapshot base, child;
  base.add(100, Kind::Object, true).shape.locked = true;
  base.add(101, Kind::Root, true);
  child.add(100, Kind::Object).shape.locked = true;
  child.add(101, Kind::Root);
  child.add(102, Kind::Object).shape.parent = &base;
  Plan added;
  assert(!difference(base, child, added) && added.added.size() == 1);
  child.rows[2].node = 102;
  Plan removed;
  assert(!difference(child, base, removed) && removed.removed.size() == 1);
  child.rows[0].shape.locked = false;
  rejection(base, child, "builder_inputs");

  Plan batch;
  assert(!difference(full, smaller, batch) && batch.removed.size() == 1000);
  assert(smaller.visits == 1000);
  Index map;
  map.reset(2);
  for (int i = 0; i < 30000; i++)
    map.add(&full.rows[i], i);
  for (int i = 0; i < 30000; i++)
    assert(map.find(&full.rows[i]) == i);
  map.reset(1);
  assert(map.find(&full.rows[9999]) == -1);

  /* Replay independent random permutations. Retain the callback of the matching ID,
   * never that of whichever object used to occupy the new slot. */
  std::mt19937 rng(42);
  for (int n : {2, 31, 30000}) {
    Snapshot baseline;
    std::vector<int> ids;
    for (int i = 1; i <= n; i++) {
      baseline.add(i, Kind::Object, true).base = i - 1;
      ids.push_back(i);
    }
    for (int trial = 0; trial < 25; ++trial) {
      std::shuffle(ids.begin(), ids.end(), rng);
      Snapshot changed;
      const int gone = ids.back();
      changed.add(n + 1, Kind::Object).base = 0;
      for (int i = 0; i < n - 1; i++) {
        changed.add(ids[i], Kind::Object).base = i + 1;
      }
      Plan plan;
      assert(!difference(baseline, changed, plan));
      assert(changed.visits <= n + 1);
      assert(plan.removed.size() == 1 && plan.removed[0]->id == gone);
      assert(plan.added.size() == 1 && plan.added[0]->id == n + 1);
      for (int i = 1; i < n; i++) {
        Row &r = changed.rows[i];
        assert(r.node == r.id && r.flags == -r.id);
        assert(r.old_base == r.id - 1 && r.base == i);
      }
    }
  }
}
