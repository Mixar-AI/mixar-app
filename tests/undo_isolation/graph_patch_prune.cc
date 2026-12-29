/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Compile the real pruning pass with only its graph containers substituted. */
#include "graph_patch_prune.hh"

#include <cassert>
#include <map>
#include <optional>
#include <set>
#include <vector>

#define BLI_assert assert
#define ELEM(value, a, b) ((value) == (a) || (value) == (b))
#define DEG_DEBUG_PRINTF(...) ((void)0)

namespace blender::deg {
template<class T, int = 0> struct Vector : std::vector<T> {
  using std::vector<T>::vector;
  void append(T t)
  {
    this->push_back(t);
  }
  bool is_empty() const
  {
    return this->empty();
  }
  T &last()
  {
    return this->back();
  }
  T pop_last()
  {
    T t = last();
    this->pop_back();
    return t;
  }
  int64_t first_index_of(T t) const
  {
    auto found = std::find(this->begin(), this->end(), t);
    assert(found != this->end());
    return found - this->begin();
  }
  void remove_and_reorder(int64_t i)
  {
    this->at(i) = last();
    this->pop_back();
  }
};

struct OperationNode;
struct ComponentNode {
  Vector<OperationNode *> operations;
};
enum class NodeType { OPERATION, TIMESOURCE };
struct Node {
  NodeType type = NodeType::TIMESOURCE;
  Vector<Relation *> inlinks, outlinks;
  OperationNode *get_exit_operation()
  {
    return type == NodeType::OPERATION ? reinterpret_cast<OperationNode *>(this) : nullptr;
  }
};

enum OperationFlag { DEPSOP_FLAG_PINNED = 1, DEPSOP_FLAG_RETIRED = 2 };
struct OperationNode : Node {
  int flag = 0;
  uint32_t patch_order = 0;
  ComponentNode *owner;
  bool noop;
  bool is_noop() const
  {
    return noop;
  }
  OperationNode(ComponentNode &component, bool noop = true) : owner(&component), noop(noop)
  {
    type = NodeType::OPERATION;
    component.operations.append(this);
  }
};
struct Relation {
  Node *from, *to;
  Relation(Node &a, Node &b) : from(&a), to(&b)
  {
    from->outlinks.append(this);
    to->inlinks.append(this);
  }
  void unlink()
  {
    from->outlinks.remove_and_reorder(from->outlinks.first_index_of(this));
    to->inlinks.remove_and_reorder(to->inlinks.first_index_of(this));
  }
};
struct Touched : std::set<ComponentNode *> {
  bool add(ComponentNode *c)
  {
    return insert(c).second;
  }
  void remove(ComponentNode *c)
  {
    erase(c);
  }
};
using Entries = Vector<patch::PrunedLink, 1>;
struct Pruned : std::map<ComponentNode *, Entries> {
  Entries &lookup_or_add_default(ComponentNode *c)
  {
    return (*this)[c];
  }
  std::optional<Entries> pop_try(ComponentNode *c)
  {
    if (!contains(c))
      return {};
    return extract(c).mapped();
  }
};
struct Depsgraph {
  Pruned patch_pruned;
  Touched *patch_touched = nullptr;
  Vector<OperationNode *> operations;
  Vector<Relation *> recycled_relations;
};
}  // namespace blender::deg

#include "deg_builder_remove_noop.cc"

using namespace blender::deg;

int main()
{
  Depsgraph g;
  Node time;
  ComponentNode c, remote, added;
  OperationNode source(c, false), middle(c), sink(c), sibling(c), pinned(c),
      foreign(remote, false);
  pinned.flag |= DEPSOP_FLAG_PINNED;
  Relation chain(source, middle), local(middle, sink), other(source, sibling),
      keep(source, pinned);
  Relation tick(time, sink), cow(foreign, sink), tick2(time, sink), duplicate(middle, sink);
  Relation untouched(time, foreign);
  g.operations = {&source, &middle, &sink, &sibling, &pinned, &foreign};
  std::reverse(c.operations.begin(), c.operations.end());
  auto inputs = sink.inlinks;
  auto outputs = middle.outlinks;
  auto before = source.outlinks;
  deg_graph_remove_unused_noops(&g);
  auto dormant = [&]() {
    assert(sink.inlinks == Vector<Relation *>{&cow});
    assert(middle.inlinks == Vector<Relation *>{&chain}); /* One layer, no cascade. */
    assert(middle.outlinks.empty());
    assert(pinned.inlinks == Vector<Relation *>{&keep});
    assert(time.outlinks == Vector<Relation *>{&untouched});
    assert(g.patch_pruned.at(&c).size() == 5);
  };
  dormant();
  Touched changed;
  g.patch_touched = &changed;
  g.operations.clear();
  for (int i = 0; i < 8; ++i) {
    patch::touch_component(g, &foreign);
    deg_graph_remove_unused_noops(&g);
    dormant();
    changed.clear();
    patch::touch_component(g, &sink);
    patch::touch_component(g, &source);
    assert(sink.inlinks == inputs && middle.outlinks == outputs && source.outlinks == before);
    Relation use(sink, foreign);
    deg_graph_remove_unused_noops(&g);
    assert(sink.inlinks == inputs && middle.outlinks == outputs);
    assert(g.patch_pruned.at(&c).size() == 1);
    changed.clear();
    patch::touch_component(g, &sink);
    use.unlink();
    deg_graph_remove_unused_noops(&g);
    dormant();
    changed.clear();
  }
  patch::forget_component(g, &c);
  assert(g.patch_pruned.empty() && g.recycled_relations.size() == 5);
  sink.flag |= DEPSOP_FLAG_RETIRED;
  patch::touch_component(g, &sink);
  assert(changed.empty());
  OperationNode fresh(added);
  g.operations.append(&fresh);
  patch::touch_component(g, &fresh);
  Relation new_tick(time, fresh);
  deg_graph_remove_unused_noops(&g);
  assert(fresh.inlinks.empty() && g.patch_pruned.at(&added).size() == 1);
}
