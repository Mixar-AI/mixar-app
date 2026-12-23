/* SPDX-FileCopyrightText: 2020 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#include <algorithm>
#include <deque>

#include "intern/builder/deg_builder_remove_noop.h"

#include "intern/node/deg_node.hh"
/* MIXAR graph patch begin */
#include "intern/node/deg_node_component.hh"
/* MIXAR graph patch end */
#include "intern/node/deg_node_operation.hh"

#include "intern/debug/deg_debug.h"
#include "intern/depsgraph.hh"
#include "intern/depsgraph_relation.hh"

#include "DEG_depsgraph_debug.hh"

namespace blender::deg {

static inline bool is_unused_noop(OperationNode *op_node)
{
  if (op_node == nullptr) {
    return false;
  }
  if (op_node->flag & OperationFlag::DEPSOP_FLAG_PINNED) {
    return false;
  }
  return op_node->is_noop() && op_node->outlinks.is_empty();
}

static inline bool is_removable_relation(const Relation *relation)
{
  if (relation->from->type != NodeType::OPERATION || relation->to->type != NodeType::OPERATION) {
    return true;
  }

  const OperationNode *operation_from = static_cast<OperationNode *>(relation->from);
  const OperationNode *operation_to = static_cast<OperationNode *>(relation->to);

  /* If the relation connects two different IDs there is a high risk that the removal of the
   * relation will make it so visibility flushing is not possible at runtime. This happens with
   * relations like the DoF on camera of custom shape on bones: such relation do not lead to an
   * actual depsgraph evaluation operation as they are handled on render engine level.
   *
   * The indirectly linked objects could have some of their components invisible as well, so
   * also keep relations which connect different components of the same object so that visibility
   * tracking happens correct in those cases as well. */
  return operation_from->owner == operation_to->owner;
}

/* MIXAR graph patch begin */
namespace patch {

void touch_component(Depsgraph &graph, Node *node)
{
  if (node->type != NodeType::OPERATION)
    return;
  auto *op = static_cast<OperationNode *>(node);
  if (op->flag & DEPSOP_FLAG_RETIRED || !graph.patch_touched->add(op->owner))
    return;
  if (auto saved = graph.patch_pruned.pop_try(op->owner)) {
    while (!saved->is_empty()) {
      const PrunedLink link = saved->pop_last();
      Relation *edge = link.edge;
      restore_link(edge->to->inlinks, edge, link.input);
      restore_link(edge->from->outlinks, edge, link.output);
    }
  }
}

void forget_component(Depsgraph &graph, ComponentNode *component)
{
  if (auto saved = graph.patch_pruned.pop_try(component))
    for (const PrunedLink &link : *saved)
      graph.recycled_relations.append(link.edge);
}

/* Save exactly the swaps performed by Relation::unlink. The time source
 * is the sole non-operation endpoint emitted by relation builders. */
static void prune(Depsgraph &graph, Relation *edge)
{
  auto *op = static_cast<OperationNode *>(edge->to);
  auto &in = op->inlinks;
  auto &out = edge->from->outlinks;
  const int64_t input = in.first_index_of(edge);
  const int64_t output = out.first_index_of(edge);
  BLI_assert(ELEM(edge->from->type, NodeType::OPERATION, NodeType::TIMESOURCE));
  graph.patch_pruned.lookup_or_add_default(op->owner).append(
      {edge, input, edge->from->type == NodeType::TIMESOURCE ? -1 : output});
  in.remove_and_reorder(input);
  out.remove_and_reorder(output);
}

}  // namespace patch
/* MIXAR graph patch end */

void deg_graph_remove_unused_noops(Depsgraph *graph)
{
  std::deque<OperationNode *> queue;

  /* MIXAR graph patch begin */
  /* During append, operations contains just the new owners. Finalized
   * component vectors can be in hash order, so replay retained sinks in
   * their original order. No edge is unlinked until all sinks are known. */
  uint32_t order = 0;
  for (OperationNode *node : graph->operations) {
    node->patch_order = order++;
    if (graph->patch_touched)
      graph->patch_touched->remove(node->owner);
    /* MIXAR graph patch end */
    if (is_unused_noop(node)) {
      queue.push_back(node);
    }
  }

  /* MIXAR graph patch begin */
  if (graph->patch_touched) {
    for (ComponentNode *component : *graph->patch_touched) {
      const auto begin = queue.size();
      for (OperationNode *op : component->operations)
        if (is_unused_noop(op))
          queue.push_back(op);
      std::sort(queue.begin() + begin, queue.end(), [](OperationNode *a, OperationNode *b) {
        return a->patch_order < b->patch_order;
      });
    }
  }
  /* MIXAR graph patch end */
  Vector<Relation *> relations_to_remove;

  while (!queue.empty()) {
    OperationNode *to_remove = queue.front();
    queue.pop_front();

    for (Relation *rel_in : to_remove->inlinks) {
      if (!is_removable_relation(rel_in)) {
        continue;
      }

      Node *dependency = rel_in->from;
      relations_to_remove.append(rel_in);

      /* Queue parent no-op node that has now become unused. */
      OperationNode *operation = dependency->get_exit_operation();
      if (is_unused_noop(operation)) {
        queue.push_back(operation);
      }
    }

    /* TODO(Sybren): Remove the node itself. */
  }

  /* Remove the relations. */
  for (Relation *relation : relations_to_remove) {
    /* MIXAR graph patch begin */
    patch::prune(*graph, relation);
    /* MIXAR graph patch end */
  }

  DEG_DEBUG_PRINTF((blender::Depsgraph *)graph,
                   BUILD,
                   "Removed %d relations to no-op nodes\n",
                   int(relations_to_remove.size()));
}

}  // namespace blender::deg
