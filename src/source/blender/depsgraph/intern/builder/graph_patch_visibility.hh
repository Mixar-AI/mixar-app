/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdint>
#include <vector>

namespace blender::deg::patch {

/* The two bits are independent. Muting never suppresses possible visibility. */
struct VisibilityBounds {
  enum : uint8_t { Possible = 1, Actual = 2, Both = 3 };
  static uint8_t seed(bool visible, bool enabled, bool visibility, bool synchronization)
  {
    if (synchronization)
      return Both;
    if (!visible)
      return 0;
    return enabled || visibility ? Both : Possible;
  }

  static uint8_t transfer(bool synchronization, bool blocked, bool same_component, bool mute)
  {
    if (synchronization || blocked)
      return 0;
    return mute && !same_component ? Possible : Both;
  }

  struct Component {
    int owner;
    uint8_t low, high;
  };
  struct Operation {
    int component;
    uint8_t low;
  };
  struct Edge {
    int source, target;
    uint8_t mask;
    bool fanout;
  };
  std::vector<Component> components;
  std::vector<Operation> operations;
  std::vector<Edge> edges;

  int component(int owner, uint8_t initial)
  {
    components.push_back({owner, initial, initial});
    return int(components.size()) - 1;
  }
  int operation(int component)
  {
    operations.push_back({component, components[component].low});
    return int(operations.size()) - 1;
  }

  /* A DAG guarantees a downstream operation has run before its predecessor.
   * It does not guarantee that a sibling operation of its component has run.
   * Prove equality even under those two extreme interpretations of sibling
   * order. No live bits change until the entire solution is certified. */
  bool solve(int64_t budget)
  {
    bool changed;
    do {
      changed = false;
      for (const Edge &edge : edges) {
        if (--budget < 0)
          return false;
        Operation &src = operations[edge.source];
        const Operation &dst = operations[edge.target];
        Component &from = components[src.component];
        const uint8_t low = dst.low & edge.mask;
        const uint8_t high = components[dst.component].high & edge.mask;
        auto grow = [&](uint8_t &bits, uint8_t demand) {
          changed |= (bits | demand) != bits;
          bits |= demand;
        };
        grow(src.low, low);
        grow(from.low, low);
        grow(from.high, high);
        if (edge.fanout && high) {
          /* Components are contiguous per ID. A promotion from VISIBILITY
           * makes every component visible, even ones already visited. */
          int first = src.component;
          while (first && components[first - 1].owner == from.owner)
            --first;
          for (int i = first; i < int(components.size()) && components[i].owner == from.owner; ++i)
          {
            if (--budget < 0)
              return false;
            grow(components[i].low, low);
            grow(components[i].high, high);
          }
        }
      }
    } while (changed);
    for (const Component &component : components)
      if (component.low != component.high)
        return false;
    return true;
  }
};
}  // namespace blender::deg::patch
