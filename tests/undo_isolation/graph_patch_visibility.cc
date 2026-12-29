/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch_visibility.hh"
#include "graph_patch_callback.hh"

#include <algorithm>
#include <cassert>
#include <cstdio>
#include <random>

using namespace blender::deg::patch;
using Bounds = VisibilityBounds;

static void callbacks()
{
  record_callbacks() = true;
  int a, b;
  auto make = [&](int index) -> Callback {
    return [layer = 0, scene = &a, cow = &b, index, from_set = false](blender::Depsgraph *) {
      assert(!layer && !from_set && scene != cow && index >= 0);
    };
  };
  Callback first = make(1), second = make(2);
  const Witness *x = first.target<Witness>(), *y = second.target<Witness>();
  assert(x && y && x->target == y->target);
  assert(x->size == 32 && x->field(0, 0) && x->field(8, &a));
  assert(x->field(16, &b) && !x->field(16, &a) && x->field(24, 1));
  assert(!y->field(24, 1) && y->field(28, false) && !y->field(32, 0));
  second = [](blender::Depsgraph *) {};
  assert(second.target<Witness>()->target != x->target);
  first(nullptr);
  record_callbacks() = false;
  assert(!make(1).target<Witness>());
  Callback noop = nullptr;
  assert(!noop);
}

/* Independent single visit in a randomly chosen reverse topological order.
 * Each visit observes the current shared component value, like Blender. */
static std::vector<uint8_t> stock(const Bounds &b, std::mt19937 &rng)
{
  std::vector<uint8_t> flags;
  for (auto c : b.components)
    flags.push_back(c.low);
  std::vector<int> pending(b.operations.size());
  std::vector<int> ready;
  for (auto edge : b.edges)
    ++pending[edge.source];
  for (int i = 0; i < int(pending.size()); ++i)
    if (!pending[i])
      ready.push_back(i);
  while (!ready.empty()) {
    std::swap(ready.back(), ready[rng() % ready.size()]);
    const int op = ready.back();
    ready.pop_back();
    for (auto edge : b.edges) {
      if (edge.target != op)
        continue;
      const int source = b.operations[edge.source].component;
      const uint8_t demand = flags[b.operations[op].component] & edge.mask;
      if (edge.fanout) {
        for (int i = 0; i < int(flags.size()); ++i)
          if (b.components[i].owner == b.components[source].owner)
            flags[i] |= demand;
      }
      else
        flags[source] |= demand;
      if (--pending[edge.source] == 0)
        ready.push_back(edge.source);
    }
  }
  return flags;
}

static void controls()
{
  assert(Bounds::seed(false, true, true, false) == 0);
  assert(Bounds::seed(false, false, false, true) == Bounds::Both);
  assert(Bounds::seed(true, false, false, false) == Bounds::Possible);
  assert(Bounds::seed(true, false, true, false) == Bounds::Both);
  assert(Bounds::transfer(true, false, true, false) == 0);
  assert(Bounds::transfer(false, true, false, false) == 0);
  assert(Bounds::transfer(false, false, true, true) == Bounds::Both);
  assert(Bounds::transfer(false, false, false, true) == Bounds::Possible);
  Bounds b;
  const int a = b.operation(b.component(0, 0));
  const int x = b.operation(b.component(1, 0));
  const int y = b.operation(1);
  b.operation(b.component(1, 0));
  const int z = b.operation(b.component(2, Bounds::Both));
  b.edges = {{a, x, Bounds::Both, false}, {y, z, Bounds::Both, true}};
  auto ambiguous = b;
  assert(!ambiguous.solve(100));
  b.edges.push_back({x, y, Bounds::Both, true});
  auto limited = b;
  assert(!limited.solve(1));
  auto enabled = b;
  assert(enabled.solve(100));
  for (auto c : enabled.components)
    assert(c.low == Bounds::Both);
  b.edges[1].mask = Bounds::Possible;
  auto muted = b;
  assert(muted.solve(100));
  assert(muted.components[0].low == Bounds::Possible);
  assert(muted.components[2].low == Bounds::Possible);
  b.edges.erase(b.edges.begin() + 1);
  assert(b.solve(100) && b.components[0].low == 0);
}

int main()
{
  callbacks();
  controls();
  std::mt19937 rng(362);
  int proven = 0;
  for (int trial = 0; trial < 10000; ++trial) {
    Bounds b;
    for (int id = 0; id < 5; ++id) {
      const int seed = rng() % 3;
      for (int i = 0; i < 3; ++i) {
        const int c = b.component(
            id, seed == 0 ? 0 : (seed == 1 && i != 0 ? Bounds::Possible : Bounds::Both));
        b.operation(c);
        if (rng() % 2)
          b.operation(c);
      }
    }
    for (int i = 0; i < int(b.operations.size()); ++i) {
      for (int j = i + 1; j < int(b.operations.size()); ++j) {
        if (rng() % 9)
          continue;
        const int source = b.operations[i].component, target = b.operations[j].component;
        const bool muted = source != target && rng() % 4 == 0;
        b.edges.push_back({i, j, muted ? Bounds::Possible : Bounds::Both, source % 3 == 0});
      }
    }
    std::shuffle(b.edges.begin(), b.edges.end(), rng);
    auto candidate = b;
    if (!candidate.solve(50000))
      continue;
    ++proven;
    for (int i = 0; i < 6; ++i) {
      const auto expected = stock(b, rng);
      for (int j = 0; j < int(expected.size()); ++j)
        assert(candidate.components[j].low == expected[j]);
    }
  }
  assert(proven > 1000 && proven < 10000);
  printf("visibility DAGs proven=%d fallback=%d orders=%d\n", proven, 10000 - proven, 6 * proven);
}
