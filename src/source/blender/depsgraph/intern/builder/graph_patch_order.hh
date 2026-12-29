/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <algorithm>
#include <cassert>
#include <cstddef>
#include <map>
#include <vector>

namespace blender::deg::patch {

/* The scene evaluation edge follows every direct base, including flat bases
 * omitted by the probe. Require exactly one edge per slot and the terminator. */
template<class Edges, class Slot>
bool layer_slots(const Edges &edges, size_t bases, Slot slot, Edges &ordered)
{
  if (size_t(edges.size()) != bases + 1)
    return false;
  ordered.resize(bases + 1, nullptr);
  for (auto *edge : edges) {
    const int position = slot(edge);
    if (position < 0 || size_t(position) > bases || ordered[position])
      return false;
    ordered[position] = edge;
  }
  return true;
}

/* The ledger already proved a bijection. Replace only its own slots,
 * leaving prerequisites from other builder passes at their positions. */
template<class Set, class Edges, class Slots, class Resolve>
void publish_slots(Edges &edges, const Slots &slots, Resolve resolve)
{
  Set selected;
  for (const auto &item : slots)
    selected.add(resolve(item));
  size_t i = 0;
  for (auto *&edge : edges)
    if (selected.contains(edge))
      edge = resolve(slots[i++]);
  assert(i == size_t(slots.size()));
}

/* Match every occurrence before publishing a permutation. Identical parallel
 * relations occupy distinct slots. A missing or surplus incidence is a refusal. */
template<class Key, class Value> class OrderedSlots {
  std::map<Key, std::vector<Value>> available_;

 public:
  void add(const Key &key, Value value)
  {
    available_[key].push_back(value);
  }
  bool take(const Key &key, Value &value)
  {
    auto it = available_.find(key);
    if (it == available_.end())
      return false;
    value = it->second.back();
    it->second.pop_back();
    if (it->second.empty())
      available_.erase(it);
    return true;
  }
  bool empty() const { return available_.empty(); }
  const Value &first() const { return available_.begin()->second.back(); }
};

}  // namespace blender::deg::patch
