/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include <algorithm>

#include "graph_patch_visibility.hh"
#include "graph_patch.hh"

#include "BLI_vector_set.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/eval/deg_eval_visibility.h"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg::patch {
namespace {
using Bounds = VisibilityBounds;

bool seeded(const IDNode &id)
{
  return id.is_visible_on_build && id.is_enabled_on_eval;
}

uint8_t initial(const ComponentNode &c)
{
  return Bounds::seed(c.owner->is_visible_on_build,
                      c.owner->is_enabled_on_eval,
                      c.type == NodeType::VISIBILITY,
                      c.type == NodeType::SYNCHRONIZATION);
}

bool propagate(Depsgraph &g, DynamicVisibility &state, int &touched)
{
  if (state.changed.is_empty())
    return true;
  /* An enabled build-visible owner is a constant true boundary, even if
   * some of its operations are muted. Changed owners themselves must always
   * be included, since a change to a target's mute bit affects its inputs. */
  VectorSet<IDNode *> owners;
  for (IDNode *node : state.changed)
    owners.add(node);
  int64_t budget = std::max<int64_t>(512, g.operations.size() / 4);
  Bounds bounds;
  Vector<ComponentNode *> components;
  Map<OperationNode *, int> numbers;
  for (int i = 0; i < owners.size(); ++i) {
    IDNode *node = owners[i];
    auto include = [&](Node *neighbor) {
      if (neighbor->type == NodeType::OPERATION) {
        IDNode *other = static_cast<OperationNode *>(neighbor)->owner->owner;
        if (node != other && !seeded(*other))
          owners.add(other);
      }
    };
    for (ComponentNode *c : node->components.values()) {
      components.append(c);
      const int comp = bounds.component(i, initial(*c));
      for (OperationNode *op : c->operations) {
        budget -= 1 + op->inlinks.size() + op->outlinks.size();
        if (budget < 0)
          return false;
        numbers.add_new(op, bounds.operation(comp));
        for (Relation *edge : op->inlinks)
          include(edge->from);
        for (Relation *edge : op->outlinks)
          include(edge->to);
      }
    }
  }
  const int visible = bounds.operation(bounds.component(-1, Bounds::Both));
  touched = int(numbers.size());
  for (auto entry : numbers.items()) {
    OperationNode *op = entry.key;
    for (Relation *edge : op->outlinks) {
      if (edge->to->type != NodeType::OPERATION || (edge->flag & RELATION_FLAG_CYCLIC))
        return false;
      OperationNode *target = static_cast<OperationNode *>(edge->to);
      const uint8_t mask = Bounds::transfer(target->owner->type == NodeType::SYNCHRONIZATION,
                                            edge->flag & RELATION_NO_VISIBILITY_CHANGE,
                                            op->owner == target->owner,
                                            target->flag & DEPSOP_FLAG_MUTE);
      if (!mask)
        continue;
      bounds.edges.push_back({entry.value,
                              numbers.lookup_default(target, visible),
                              mask,
                              op->owner->type == NodeType::VISIBILITY});
    }
  }
  if (!bounds.solve(budget))
    return false;
  /* Possible visibility is static. A different result would invalidate
   * finalized masks, so defer to the stock evaluator in that case. */
  for (int i : components.index_range()) {
    if (components[i]->possibly_affects_visible_id !=
        bool(bounds.components[i].low & Bounds::Possible))
      return false;
  }
  for (int i : components.index_range()) {
    const bool actual = bounds.components[i].low & Bounds::Actual;
    state.build_inputs &= components[i]->affects_visible_id == actual;
    components[i]->affects_visible_id = actual;
  }
  return true;
}

}  // namespace

bool verify_visibility(Depsgraph &g)
{
  auto capture = [&]() {
    Vector<uint8_t> flags;
    flags.reserve(g.operations.size() + g.id_nodes.size());
    for (IDNode *id : g.id_nodes)
      for (ComponentNode *c : id->components.values())
        flags.append((c->possibly_affects_visible_id << 1) | c->affects_visible_id);
    for (OperationNode *op : g.operations)
      flags.append(op->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY);
    return flags;
  };
  const auto before = capture();
  deg_graph_flush_visibility_flags(&g);
  const auto after = capture();
  for (int i : before.index_range()) {
    if (before[i] != after[i]) {
      fprintf(stderr,
              "MIXAR_DEG result=full reason=mismatch detail=dynamic_visibility "
              "bitset_index=%d patch_ms=0 total_ms=0\n",
              i);
      return false;
    }
  }
  return true;
}

bool flush_dynamic_visibility(Depsgraph &g)
{
  DynamicVisibility &state = g.patch_snapshot->dynamic;
  if (!state.armed || g.has_animated_visibility || g.patch_visibility_cycle)
    return false;
  const double start = BLI_time_now_seconds();
  int touched = 0;
  const bool solved = propagate(g, state, touched);
  const double elapsed = (BLI_time_now_seconds() - start) * 1000;
  if (state.trace)
    fprintf(stderr,
            "MIXAR_VIS result=%s changed=%lld operations=%d ms=%.3f\n",
            solved ? "local" : "full",
            static_cast<long long>(state.changed.size()),
            touched,
            elapsed);
  state.changed.clear();
  if (!solved) {
    state.armed = false;
    return false;
  }
  state.certified = state.build_inputs;
  g.need_update_nodes_visibility = false;
  if (state.verify && !verify_visibility(g))
    g.patch_snapshot.reset();
  return true;
}
}  // namespace blender::deg::patch
