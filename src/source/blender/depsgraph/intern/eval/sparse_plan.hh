/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace blender::deg::sparse {

/* Side-effect-free simulation of the stage. Include NOOPs, count parents outside this stage,
 * and apply stage restrictions only once all non-cyclic, visible dirty parents have run. */
template<class Op> struct Plan {
  std::unordered_map<Op *, unsigned> waiting;
  std::unordered_set<Op *> runs;
  bool unique = true;

  template<class Range, class VisibleDirty, class Parents, class Children, class Allowed>
  Plan(const Range &nodes,
       VisibleDirty visible_dirty,
       Parents parents,
       Children children,
       Allowed allowed)
  {
    std::vector<Op *> ready;
    for (Op *op : nodes) {
      if (!visible_dirty(op)) {
        continue;
      }
      unsigned count = 0;
      parents(op, [&](Op *parent) { count += visible_dirty(parent); });
      unique &= waiting.emplace(op, count).second;
      if (!count) {
        ready.push_back(op);
      }
    }
    while (!ready.empty()) {
      Op *op = ready.back();
      ready.pop_back();
      if (!allowed(op) || !runs.insert(op).second) {
        continue;
      }
      children(op, [&](Op *child) {
        auto it = waiting.find(child);
        if (it != waiting.end() && --it->second == 0) {
          ready.push_back(child);
        }
      });
    }
  }

  bool matches(const Plan &other) const
  {
    /* Check blocked inputs too. A missing parent counter could corrupt a later stage. */
    return unique && other.unique && runs == other.runs && waiting == other.waiting;
  }
};

}  // namespace blender::deg::sparse
