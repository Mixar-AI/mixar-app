/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Kept independent of DNA so the exact admission rules can be exercised standalone. */
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <string>
#include <unordered_set>
#include <utility>
#include <vector>

namespace blender::deg::patch {

/* Only a refusal can be cached. Reopen on a change to the blocker or the work scale.
 * The guard never certifies an update as safe. */
struct Limit {
  int64_t operations = 0;
  double full_ms = 0;

  bool reuse(int64_t current, bool same_layer, bool same_blocker) const
  {
    return same_layer && same_blocker && !changed(current);
  }

  bool changed(int64_t current) const
  {
    return current < operations - operations / 8 || current > operations + operations / 8;
  }
};

/* The preceding nine updates leave a fractional allowance for a tenth refusal.
 * Never throttle verification or cache a refusal due to the moving window. */
struct Window {
  double fractions[9] = {};
  int cursor = 0;
  bool opened = false;
  double certified_ms = 0;

  void record(double fraction)
  {
    fractions[cursor] = fraction;
    cursor = (cursor + 1) % 9;
  }

  double allowance(double full, bool successful, bool verify, const char *&policy) const
  {
    if (verify) {
      policy = "verify";
      return 0;
    }
    /* A tiny graph's cold capture and clock jitter can both exceed its
     * measured build time. Bound the retry instead of losing the baseline. */
    if (successful && full < 2.0) {
      policy = "floor";
      return 2.0;
    }
    double used = 0;
    int failures = 0;
    for (double fraction : fractions) {
      used += fraction;
      failures += fraction > 0;
    }
    double normal = successful ? full : std::max(10.0, full * .2);
    policy = successful ? "break_even" : full < 50 ? "floor" : "initial";
    /* Leave room for a normal cold attempt until backoff is needed. */
    if (failures >= 2 || used >= .285 - .2) {
      const double left = std::max(0.0, .285 - used) * full;
      /* Once a baseline has been proved, preserve enough time to repeat
       * the last successful capture. Otherwise one expensive refusal on a
       * small graph can discard a perfectly usable baseline for nine frames. */
      if (successful && certified_ms > 0 && left < certified_ms * 2) {
        policy = "recovery";
        return std::min(full, 2 * certified_ms);
      }
      if (left < normal) {
        policy = "backoff";
        return left;
      }
    }
    return normal;
  }
};

/* A length-delimited path per link preserves array positions, type and encounter
 * order, even when two paths resolve to the same ID. Only links allocate bytes. */
struct PropertyPath {
  const PropertyPath *parent;
  const char *name;
  int type, index;

  template<class T> static void encode(std::string &out, const T &value)
  {
    out.append(reinterpret_cast<const char *>(&value), sizeof(value));
  }
  void append(std::string &out) const
  {
    if (parent)
      parent->append(out);
    encode(out, type);
    encode(out, index);
    out.append(name);
    out.push_back(0);
  }
  void link(std::string &out, const void *target, uint32_t uid) const
  {
    const size_t start = out.size();
    append(out);
    encode(out, out.size() - start);
    encode(out, target);
    encode(out, uid);
  }
};

enum class Kind : uint8_t {
  Root,
  Collection,
  Object,
  Opaque,
  Mesh,
  Material,
  Shader,
  Image,
  Key,
  Action,
  Curve,
  GeometryTree
};

enum class CopyState : uint8_t { Invalid, Inspect, Expanded, Clean, Unexpanded };

struct Shape {
  uint32_t uid;
  Kind kind;
  const void *data = nullptr;
  const void *parent = nullptr;
  const void *collection = nullptr;
  int first = 0, count = 0;

  bool locked = false, unit = false, retire = false;
  int attributes = 0;
  uint32_t mode = 0;
  const void *deep = nullptr;
  bool expanded = false, visible = true, mesh_user = false;

  bool variable() const
  {
    return !locked && (kind == Kind::Collection || kind == Kind::Object || kind == Kind::Mesh ||
                       kind == Kind::Material || kind == Kind::Shader || kind == Kind::Image ||
                       kind == Kind::Key || kind == Kind::Action || kind == Kind::Curve ||
                       kind == Kind::GeometryTree);
  }
};

inline bool replaceable(const Shape &a, const Shape &b)
{
  if (a.uid != b.uid || a.kind != b.kind || !a.variable() || !b.variable() ||
      (a.kind != Kind::Action && a.attributes != b.attributes) ||
      (a.kind != Kind::Mesh && a.kind != Kind::Object && a.data != b.data))
    return false;
  return a.kind == Kind::Object || a.kind == Kind::Mesh || a.kind == Kind::Key ||
         a.kind == Kind::Collection || a.kind == Kind::Action || a.kind == Kind::Curve;
}

struct CollectionCounts {
  int member = 0, geometry = 0, hierarchy = 0;
};

template<class Lookup> void count_primary(const Shape &shape, int sign, Lookup lookup)
{
  if (shape.collection)
    lookup(shape.collection).member += sign;
  if (shape.deep) {
    auto &counts = lookup(shape.deep);
    counts.member += sign;
    counts.geometry += sign;
  }
}

/* Primary object memberships live in the row. Secondary memberships,
 * nested instance geometry and layer-parent edges have different duplicate
 * rules. A retired endpoint has lost all its old incidences via detach(). */
template<class State, class Lookup, class First>
void count_secondary(const State &s, int sign, Lookup lookup, First first)
{
  for (auto pair : s.memberships)
    if (auto *c = lookup(pair))
      c->member += sign;
  for (auto pair : s.extra_deep)
    if (auto *c = lookup(pair)) {
      c->member += sign;
      c->geometry += sign;
    }
  for (auto [parent, child] : s.children)
    if (auto *c = lookup(std::make_pair(child, parent)))
      c->geometry += sign;
  for (auto pair : s.hierarchy)
    if (first(pair))
      if (auto *c = lookup(pair))
        c->hierarchy += sign;
}

/* The caller has already matched addresses. Slots are slices of two distinct pools. */
template<class Slots>
const char *compare(const Shape &a, const Slots &as, const Shape &b, const Slots &bs)
{
  if (a.uid != b.uid || a.kind != b.kind) {
    return "identity";
  }
  if (a.locked != b.locked || a.attributes != b.attributes) {
    return "builder_inputs";
  }
  if (a.parent != b.parent || a.data != b.data) {
    return "dependency";
  }
  /* Membership is a contribution of the collection. It has a separate
   * edge difference even when neither endpoint needs new operations. */
  if (a.visible != b.visible || (a.expanded != b.expanded && !a.variable()))
    return "exposure";
  if (a.mesh_user != b.mesh_user)
    return "mesh_user";
  if (a.count != b.count) {
    return "slots";
  }
  for (int i = 0; i < a.count; ++i) {
    if (as[a.first + i] != bs[b.first + i]) {
      return "slots";
    }
  }
  return nullptr;
}

/* The full relation builder emits a slot block per object user, followed
 * by the mesh copy dependency. Keep that dependency last on a retained
 * mesh too. Only the newly appended tail and its predecessor are touched. */
template<class Edges, class IsSlot, class IsCopy>
void restore_slot_order(Edges &edges, IsSlot slot, IsCopy copy)
{
  auto first = edges.end();
  while (first != edges.begin() && slot(*(first - 1)))
    --first;
  if (first != edges.begin() && first != edges.end() && copy(*(first - 1)))
    std::rotate(first - 1, first, edges.end());
}

/* Never take the same edge twice when either slots or removed users repeat. */
template<class Slots, class Edges, class Cursor, class Output, class Match>
bool collect_slots(const Shape &mesh,
                   const Slots &slots,
                   const Edges &incoming,
                   Cursor cursor,
                   Output &result,
                   Match match)
{
  for (int i = 0; i < mesh.count; ++i) {
    auto *material = slots[mesh.first + i];
    if (!material) {
      continue;
    }
    bool found = false;
    size_t &next = cursor(material);
    while (next < size_t(incoming.size())) {
      auto *edge = incoming[next++];
      if (match(edge, material)) {
        result.append(edge);
        found = true;
        break;
      }
    }
    if (!found) {
      return false;
    }
  }
  return true;
}

template<class Op, class Set, class Retire>
void detach(Op *op, Set &removed, Set &tags, Retire retire)
{
  removed.add(op);
  tags.remove(op);
  for (auto *edge : op->inlinks)
    retire(edge);
  for (auto *edge : op->outlinks)
    retire(edge);
}

template<class State, class Plan> const char *batch_cost(const State &old, State &now, Plan &plan)
{
  /* Approximate builder work in operations plus slot edges. Use the live graph's
   * operation count as the budget so the crossover scales with the scene. */
  int64_t cost = 0;
  auto charge = [&](const auto *row) {
    cost += (row->shape.kind == Kind::Object ? 32 : 8) + row->shape.count;
    if (!plan.added.is_empty() && cost > old.operations) {
      plan.culprit = row;
      return true;
    }
    return false;
  };
  for (const auto *row : plan.removed) {
    if (charge(row))
      return "batch_cost";
  }
  for (const auto *row : plan.added) {
    if (charge(row))
      return "batch_cost";
  }
  if (!plan.removed.is_empty() && !plan.added.is_empty()) {
    std::unordered_set<uint32_t> removed;
    for (const auto *before : plan.removed) {
      if (!now.find(before->id))
        removed.insert(before->shape.uid);
    }
    for (const auto *after : plan.added) {
      if (removed.contains(after->shape.uid)) {
        plan.culprit = after;
        return "relocated";
      }
    }
  }
  return nullptr;
}

template<class State, class Plan> const char *difference(
    const State &old, State &now, Plan &plan, bool relocated_layer = false)
{
  if (old.layer != now.layer && !relocated_layer)
    return "layer";
  int64_t scanned = 0;
  size_t cursor = 0;
  for (const auto &before : old.rows) {
    if ((++scanned & 511) == 0 && now.expired())
      return "budget";
    plan.culprit = &before;
    if (before.copy == CopyState::Invalid)
      return "evaluation_state";
    /* First-encounter order tends to match for entire runs even across edits.
     * Resynchronize at every insertion, removal or arbitrary permutation. */
    auto *after = cursor < size_t(now.rows.size()) && now.rows[cursor].id == before.id ?
                      &now.rows[cursor] :
                      now.find(before.id);
    if (!after) {
      if (!before.shape.variable() && !before.shape.unit && !before.shape.retire) {
        return "root_removed";
      }
      plan.removed.append(&before);
      continue;
    }
    cursor = size_t(after - now.rows.data()) + 1;
    const char *error = compare(before.shape, old.slots, after->shape, now.slots);
    if (!error && (before.base < 0) != (after->base < 0))
      error = "base_status";
    if (error) {
      if (!replaceable(before.shape, after->shape))
        return error;
      after->node = {};
      plan.removed.append(&before);
      continue;
    }
    /* Mode is a row value, not a builder input. Stock callbacks bind the
     * evaluated object and read its mode when executed. Publish the new
     * mode with the fresh row only after checking every structural field.
     * Opaque objects additionally require the stock probe certificate.
     * Retiring the node here would also retire its unrelated consumers. */
    if (before.shape.mode != after->shape.mode) {
      ++plan.mode_changes;
    }
    if (before.shape.collection != after->shape.collection ||
        before.shape.deep != after->shape.deep)
      plan.membership_changes.append(&before);
    after->copy = before.copy;
    after->node = before.node;
    after->flags = before.flags;
    after->old_base = before.base;
  }
  for (auto &after : now.rows) {
    if ((++scanned & 511) == 0 && now.expired())
      return "budget";
    if (!after.node) {
      if (!after.shape.variable() && !after.shape.unit) {
        plan.culprit = &after;
        return "root_added";
      }
      plan.added.append(&after);
    }
  }
  plan.culprit = nullptr;
  return batch_cost(old, now, plan);
}

/* Consume a growing queue. Every surviving row is scheduled at most once,
 * even when several inputs or multiple operations name the same owner. */
template<class State, class Plan, class Visit>
const char *follow_consumers(State &old, State &now, Plan &plan, Visit visit)
{
  auto enqueue = [&](auto id) {
    auto *row = now.find(id);
    if (!row || !row->node)
      return true;
    const auto *prior = old.find(id);
    if (!prior || !replaceable(prior->shape, row->shape)) {
      plan.culprit = prior;
      return false;
    }
    row->node = {};
    plan.removed.append(prior);
    plan.added.append(row);
    return true;
  };
  for (size_t i = 0; i < size_t(plan.removed.size()); ++i) {
    plan.culprit = plan.removed[i];
    if (now.expired())
      return "budget";
    if (now.find(plan.culprit->id))
      ++plan.replacements;
    if (const char *error = visit(plan.culprit, enqueue))
      return error;
  }
  if (plan.replacements) {
    if (const char *error = batch_cost(old, now, plan))
      return error;
    std::sort(plan.added.begin(), plan.added.end());
  }
  plan.culprit = nullptr;
  return nullptr;
}

/* Open addressing, at most half full. Invalidate the spare buffer in O(1). */
class Index {
  struct Entry {
    const void *key = nullptr;
    int value = 0;
    uint32_t stamp = 0;
  };
  std::vector<Entry> table_;
  uint32_t stamp_ = 0;
  size_t shift_ = 0;

  size_t bucket(const void *key) const
  {
    return (uint64_t(uintptr_t(key)) * 11400714819323198485ull) >> shift_;
  }

 public:
  void reset(size_t capacity)
  {
    if (++stamp_ == 0) {
      table_.clear();
      ++stamp_;
    }
    size_t size = 16;
    shift_ = 60;
    while (size < 2 * capacity || size < table_.size()) {
      size *= 2;
      --shift_;
    }
    table_.resize(size);
  }
  void prefetch([[maybe_unused]] const void *key) const
  {
#if defined(__GNUC__) || defined(__clang__)
    __builtin_prefetch(&table_[bucket(key)]);
#endif
  }
  void add(const void *key, int value)
  {
    if (size_t(value) * 2 >= table_.size()) {
      auto old = std::move(table_);
      const auto stamp = stamp_;
      reset(size_t(value) * 2);
      for (const Entry &e : old) {
        if (e.stamp == stamp) {
          add(e.key, e.value);
        }
      }
    }
    size_t i = bucket(key);
    while (table_[i].stamp == stamp_) {
      i = (i + 1) & (table_.size() - 1);
    }
    table_[i] = {key, value, stamp_};
  }
  int find(const void *key) const
  {
    size_t i = bucket(key);
    while (table_[i].stamp == stamp_) {
      if (table_[i].key == key) {
        return table_[i].value;
      }
      i = (i + 1) & (table_.size() - 1);
    }
    return -1;
  }
};

}  // namespace blender::deg::patch
