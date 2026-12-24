/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch_diff.hh"

#include <algorithm>
#include <cassert>
#include <map>
#include <set>
#include <vector>

using namespace blender::deg::patch;

template<class T> struct Vector : std::vector<T> {
  bool is_empty() const
  {
    return this->empty();
  }
  void append(T value)
  {
    this->push_back(value);
  }
  T last() const
  {
    return this->back();
  }
};
template<class T> struct Set : std::set<T> {
  bool add(T key)
  {
    return this->insert(key).second;
  }
  void remove(T key)
  {
    this->erase(key);
  }
};
struct Edge;
struct Op {
  Vector<Edge *> inlinks, outlinks;
};
struct Edge {
  Op *from, *to;
  int flag;
  Edge(Op &src, Op &dst, int flags = 0) : from(&src), to(&dst), flag(flags)
  {
    from->outlinks.append(this);
    to->inlinks.append(this);
  }
  void unlink()
  {
    assert(std::erase(from->outlinks, this) == 1);
    assert(std::erase(to->inlinks, this) == 1);
  }
};

int main()
{
  /* A retained mesh reached first by an opaque object. Each new user
   * contributes the same non-null slot sequence before the copy input. */
  std::vector<int> inputs{1, 2, 1, 0};
  for (int batch : {1, 2, 0, 32}) {
    std::vector<int> reference = inputs;
    for (int n = 0; n < batch; ++n) {
      inputs.insert(inputs.end(), {1, 2, 1});
      reference.insert(reference.end() - 1, {1, 2, 1});
    }
    assert((inputs != reference) == (batch != 0));
    restore_slot_order(inputs, [](int x) { return x != 0; }, [](int x) { return x == 0; });
    assert(inputs == reference);
  }
  Op mat, mesh, parent, child, survivor;
  Edge a(mat, mesh), b(mat, mesh), c(mat, mesh), d(mat, mesh), e(mat, mesh), f(mat, mesh);
  Edge other(mat, mesh, 4), first(mesh, parent), second(mesh, child), stays(mesh, survivor);
  Edge dependency(parent, child);

  std::map<Op *, size_t> used;
  Vector<Edge *> pending;
  Shape shape{1, Kind::Mesh};
  shape.first = 1;
  shape.count = 3;
  Op *slots[] = {&mesh, &mat, nullptr, &mat};
  auto select = [&] {
    return collect_slots(
        shape,
        slots,
        mesh.inlinks,
        [&](Op *key) -> size_t & { return used[key]; },
        pending,
        [](Edge *edge, Op *id) { return !edge->flag && edge->from == id; });
  };
  assert(select() && select());
  assert(used[&mat] == 4 && pending.size() == 4);
  used.clear();
  for (Edge *edge : pending) {
    edge->unlink();
  }
  assert(mesh.inlinks.size() == 3 && mat.outlinks.size() == 3);
  assert(select());
  assert(!select());
  assert(mesh.inlinks.size() == 3);
  Set<Op *> removed, tags;
  tags.add(&survivor);
  tags.add(&child);
  Set<Edge *> retired;
  auto retire = [&](Edge *edge) { retired.add(edge); };
  detach(&parent, removed, tags, retire);
  detach(&child, removed, tags, retire);
  assert(retired.size() == 3);
  for (Edge *edge : retired)
    edge->unlink();
  assert(removed.size() == 2 && tags.size() == 1 && tags.contains(&survivor));
  assert(parent.inlinks.empty() && parent.outlinks.empty() && child.inlinks.empty());
  assert(mesh.outlinks.size() == 1 && mesh.outlinks.last() == &stays);
  assert(survivor.inlinks.size() == 1);
}
