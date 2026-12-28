# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

from pathlib import Path
import runpy

native = runpy.run_path(str(Path(__file__).with_name("test_undo_structural.py")))["native"]


def test_keyed_boundary(tmp_path):
    native(tmp_path, r"""
#include <cassert>
#include "graph_patch_certificate.hh"
using namespace blender::deg::patch;

int main()
{
  Certificate before, after;
  before.operations.reserve(3);
  after.operations.reserve(3);
  auto add = [](Certificate &c, unsigned uid, int tag) -> OperationRecord & {
    return c.operations.emplace_back(OperationRecord{
        {uid, 2, "geometry", 4, "step", tag}, 3, true, false, false, {}});
  };
  auto &a = add(before, 1, 0), &b = add(before, 1, 1), &x = add(before, 5, 0);
  auto &y = add(after, 8, 0), &d = add(after, 1, 1), &c = add(after, 1, 0);
  a.edges = {{&b.key,"slot",0,true}, {&b.key,"slot",0,true},
             {&b.key,"copy",0,true}, {&x.key,"input",4,false}};
  c.edges = {{&d.key,"slot",0,true}, {&d.key,"slot",0,true},
             {&d.key,"copy",0,true}, {&y.key,"input",4,false}};
  OwnerRecord old{"owner", {&a, &b}}, now{"owner", {&d, &c}};
  assert(old.canonicalize() && now.canonicalize());
  std::unordered_set<unsigned> removed{5}, added{8}, none;
  assert(!old.matches(now, none, none));
  assert(!old.matches(now, removed, none));
  assert(old.matches(now, removed, added) && now.matches(old, added, removed));
  for (int change = 0; change < 9; ++change) {
    OperationRecord saved = c;
    switch (change) {
      case 0: c.edges.erase(c.edges.begin()); break;
      case 1: std::swap(c.edges[0], c.edges[2]); break;
      case 2: c.edges[0].incoming = false; break;
      case 3: c.edges[0].flags++; break;
      case 4: c.edges[0].label = "other"; break;
      case 5: c.key.names += "2"; break;
      case 6: c.key.tag++; break;
      case 7: c.key.component++; break;
      case 8: c.noop = true; break;
    }
    assert(!old.matches(now, removed, added));
    c = saved;
  }
  assert(after.payload() >= 3 * sizeof(OperationRecord) + 4 * sizeof(Incidence));
  now.operations.push_back(&c);
  assert(!now.canonicalize());
  after.clear();
  assert(!after.payload());
}
""")


def test_layer_orders(tmp_path):
    native(tmp_path, r"""
#include "graph_patch_certificate.hh"
#include "graph_patch_order.hh"
#include "graph_patch_diff.hh"
#include <cassert>
#include <numeric>
using namespace blender::deg::patch;

struct Edge { int slot; };
void arrival(int added)
{
  /* Existing flat users are absent from the residual probe. New bases occur
   * before, between and after surviving users, all before scene evaluation. */
  const int n = 4 + added;
  std::vector<Edge> storage(n + 1);
  std::vector<Edge *> actual, stock, ordered;
  for (int i = 0; i <= n; ++i) {
    storage[i].slot = i;
    stock.push_back(&storage[i]);
  }
  actual = {stock[1], stock[2], stock[n-3], stock[n-2], stock[n]};
  if (added == 1)
    actual = {stock[0], stock[1], stock[2], stock[3], stock[n]};
  for (auto *edge : stock)
    if (std::find(actual.begin(), actual.end(), edge) == actual.end())
      actual.push_back(edge);
  auto order = [&]() {
    ordered.clear();
    return layer_slots(actual, n, [](Edge *e) { return e->slot; }, ordered);
  };
  assert(actual != stock && order() && ordered == stock);
  std::swap(actual.front(), actual.back());
  assert(order() && ordered == stock);
  actual[0] = actual[1];
  assert(!order());
  actual.pop_back();
  assert(!order());
}

void certificate(int count, bool incoming)
{
  OperationRecord base{{1, 2, "", 10, "", 0}, 0, true, false, true, {}};
  std::vector<OperationKeyRecord> keys;
  for (int i = 0; i <= count + 2; ++i)
    keys.emplace_back(i+2, 3, "", 12, "", 0);
  const char *label = incoming ? "Collection -> Object hierarchy" : "View Layer flags to Object";
  const char *last = incoming ? "Copy-on-Eval Dependency" : "View Layer -> Scene Eval";
  base.edges = {{&keys[0], label, 0, incoming}, {&keys[1], label, 0, incoming},
                {&keys.back(), last, 0, incoming}};
  auto next = base;
  std::unordered_set<unsigned> cut, none;
  OrderedSlots<unsigned, Incidence> slots;
  for (int i = 2; i < count + 2; ++i) {
    next.edges.insert(next.edges.end()-1, {&keys[i], label, 0, incoming});
    cut.insert(keys[i].uid);
  }
  OwnerRecord a{"", {&base}}, b{"", {&next}};
  assert(a.matches(b, none, cut) && b.matches(a, cut, none));
  auto wrong = next;
  std::swap(wrong.edges.back(), wrong.edges[wrong.edges.size()-2]);
  OwnerRecord c{"", {&wrong}};
  assert(!b.matches(c, none, none));
  for (auto e : wrong.edges)
    slots.add(e.other->uid, e);
  for (auto &e : wrong.edges) {
    const auto i = &e - wrong.edges.data();
    assert(slots.take(next.edges[i].other->uid, e));
  }
  assert(slots.empty() && b.matches(c, none, none));
  auto extra = next.edges.front();
  assert(!slots.take(extra.other->uid, extra));
  slots.add(extra.other->uid, extra);
  slots.add(extra.other->uid, extra);
  assert(slots.take(extra.other->uid, extra) && !slots.empty());
  assert(slots.first().fields() == extra.fields());
  assert(slots.take(extra.other->uid, extra) && slots.empty());
  std::swap(wrong.edges[0], wrong.edges[1]);
  assert(!a.matches(c, none, cut) && !c.matches(a, cut, none));
  int replay = 0;
  auto permit = [&](const OperationRecord &) { ++replay; return true; };
  assert(a.compare(c, none, cut, permit) == !incoming);
  assert(replay == int(!incoming));
  wrong.edges[0].flags++;
  assert(!a.compare(c, none, cut, permit));
  assert(replay == int(!incoming));
}

struct Selection : std::unordered_set<Edge *> {
  void add(Edge *edge) { assert(insert(edge).second); }
};

void collection(int count)
{
  Edge before{-2}, copy{-1};
  const int unlink = count;
  count += 3;
  std::vector<Edge> members(count);
  std::vector<Edge *> stock, inputs{&before, &copy}, outputs{&before};
  for (int i = 0; i < count; ++i) {
    members[i].slot = i;
    stock.push_back(&members[i]);
    inputs.push_back(&members[count-1-i]);
    outputs.push_back(&members[count-1-i]);
  }
  auto restore = [&](auto &edges) {
    publish_slots<Selection>(edges, stock, [](Edge *edge) { return edge; });
    assert(edges.front() == &before && std::equal(stock.begin(), stock.end(), edges.begin()+1));
  };
  restore_slot_order(inputs, [](Edge *e) { return e->slot >= 0; },
                     [&](Edge *e) { return e == &copy; });
  restore(inputs);
  restore(outputs);
  assert(inputs.back() == &copy);
  // Unlink the whole batch. Three surviving slots still precede the copy.
  for (auto *list : {&inputs, &outputs, &stock})
    std::erase_if(*list, [&](Edge *e) { return e->slot > 0 && e->slot <= unlink; });
  assert(stock.size() == 3);
  std::reverse(inputs.begin()+1, inputs.end()-1);
  std::reverse(outputs.begin()+1, outputs.end());
  restore(inputs);
  restore(outputs);
  assert(inputs.back() == &copy);
}

int main()
{
  // First light, shared light and first constrained mesh each add one direct
  // base. Their stock units have three, one and six IDs respectively.
  for (int ids : {3, 1, 6}) {
    arrival(1);
    certificate(ids, false);
  }
  arrival(606);
  for (int count : {20, 606}) {
    collection(count);
    certificate(count, true);
    certificate(count, false);
  }
}
""")
