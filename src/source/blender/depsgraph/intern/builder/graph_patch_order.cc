/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch.hh"
#include "graph_patch_order.hh"

#include "DNA_collection_types.h"
#include "DNA_scene_types.h"
#include "intern/depsgraph_relation.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg::patch {
namespace {
OperationNode *hierarchy(Row &row, bool incoming)
{
  ComponentNode *component = row.node->find_component(NodeType::HIERARCHY);
  if (!component)
    return nullptr;
  return incoming ? component->get_entry_operation() : component->get_exit_operation();
}

bool member(const Relation &edge)
{
  return STREQ(edge.name, "Collection -> Object hierarchy") ||
         STREQ(edge.name, "Collection hierarchy");
}

OperationNode *view_source(IDNode *scene)
{
  ComponentNode *layer = scene ? scene->find_component(NodeType::LAYER_COLLECTIONS) : nullptr;
  return layer ? layer->find_operation(OperationCode::VIEW_LAYER_EVAL) : nullptr;
}

/* Validate the entire old view and the new probe before detaching anything.
 * Each retained slot has a known edge. Each hole has exactly one emitter,
 * either a certified unit input or build_object_from_view_layer_base(). */
bool plan_view(Snapshot &old, Snapshot &now, Plan &plan)
{
  plan.view = view_source(old.rows.first().node);
  OperationNode *fresh = view_source(now.probe->find_id_node(now.rows.first().id));
  if (!plan.view || !fresh)
    return false;
  auto slot = [](OperationNode *view, Relation *edge, Snapshot &s, bool probe) -> int {
    if (edge->from != view || edge->to->type != NodeType::OPERATION || edge->flag)
      return -1;
    auto *op = static_cast<OperationNode *>(edge->to);
    if (STREQ(edge->name, "View Layer -> Scene Eval") && op->owner->owner == view->owner->owner)
      return int(s.bases.size());
    if (op->opcode != OperationCode::OBJECT_FROM_LAYER_ENTRY ||
        !STREQ(edge->name, "View Layer flags to Object"))
      return -1;
    IDNode *node = op->owner->owner;
    Row *row = s.find(node->id_orig);
    return row && (probe ? s.probe->find_id_node(row->id) : row->node) == node ? row->base : -1;
  };
  Node::Relations previous;
  if (!layer_slots(plan.view->outlinks, old.bases.size(),
                   [&](Relation *edge) { return slot(plan.view, edge, old, false); }, previous))
    return false;
  if (fresh->outlinks.size() != now.residual_bases.size() + 1 ||
      slot(fresh, fresh->outlinks.last(), now, true) != now.bases.size())
    return false;
  for (int i : now.residual_bases.index_range())
    if (slot(fresh, fresh->outlinks[i], now, true) != now.residual_bases[i])
      return false;
  for (int index : now.base_rows) {
    Row &row = now.rows[index];
    if (row.node) {
      if (row.old_base < 0 || row.old_base >= old.bases.size() || old.bases[row.old_base] != row.id)
        return false;
      plan.view_slots.append(previous[row.old_base]);
    }
    else {
      if (!row.rebuilding || (row.shape.kind != Kind::Object &&
                              !plan.arriving.contains(row.shape.uid)))
        return false;
      plan.view_slots.append(nullptr);
    }
  }
  plan.view_slots.append(previous.last());
  return true;
}
}  // namespace

/* A retained object can have several parents. Emit members in gobject order
 * and parents in layer traversal order, regardless of the counts map's order.
 * Deep and layer visits consume distinct occurrences of the same pair. */
const char *plan_layer_order(Snapshot &old, Snapshot &now, Plan &plan)
{
  if (plan.order_bases && !plan_view(old, now, plan))
    return "layer_order";
  if (plan.links.is_empty() && plan.extra_edges.is_empty() &&
      old.layer_order.as_span() == now.layer_order.as_span())
    return nullptr;

  using Pair = std::pair<ID *, ID *>;
  Map<Pair, Vector<OrderedEdge, 2>> slots;
  Map<ID *, int> outputs, inputs;
  Set<Relation *> removed;
  for (Relation *edge : plan.extra_edges)
    removed.add(edge);
  for (const CollectionLink &link : plan.links) {
    if (link.kind == LinkKind::Geometry)
      continue;
    slots.lookup_or_add_default({link.source->id, link.target->id}).append({nullptr, &link});
  }
  Set<ID *> seen;
  auto sequence = [&](Row &row, bool incoming, OrderedEdge edge) {
    auto &index = incoming ? inputs : outputs;
    int &i = index.lookup_or_add(row.id, int(plan.sequences.size()));
    if (i == plan.sequences.size())
      plan.sequences.append({&row, incoming, {}});
    plan.sequences[i].edges.append(edge);
  };
  for (auto [source, target] : now.layer_order) {
    Row *from = now.find(source), *to = now.find(target);
    if (now.expired())
      return "budget";
    if (!from || !to)
      return "layer_endpoint";
    if (from->node && seen.add(source)) {
      OperationNode *op = hierarchy(*from, false);
      if (!op)
        return "layer_source";
      for (Relation *edge : op->outlinks) {
        if (!member(*edge) || removed.contains(edge))
          continue;
        IDNode *node = static_cast<OperationNode *>(edge->to)->owner->owner;
        Row *row = now.find(node->id_orig);
        if (!row || row->node != node)
          continue;
        if (edge->flag != (node->id_type == ID_OB ? 0 : RELATION_CHECK_BEFORE_ADD))
          return "layer_flags";
        slots.lookup_or_add_default({source, row->id}).append({edge, nullptr});
      }
    }
    auto *available = slots.lookup_ptr({source, target});
    if (!available || available->is_empty())
      return "layer_overlap";
    const OrderedEdge edge = available->pop_last();
    if (available->is_empty())
      slots.remove({source, target});
    sequence(*from, false, edge);
    sequence(*to, true, edge);
  }
  return slots.is_empty() ? nullptr : "layer_surplus";
}

/* All surviving and newly emitted layer incidences have been resolved.
 * Preserve slots belonging to other passes, including copy dependencies. */
void publish_layer_order(const Plan &plan)
{
  for (const LayerSequence &seq : plan.sequences) {
    if (seq.edges.size() < 2)
      continue;
    auto resolve = [](const OrderedEdge &slot) { return slot.live ? slot.live : slot.link->edge; };
    OperationNode *op = hierarchy(*seq.row, seq.incoming);
    publish_slots<Set<Relation *>>(seq.incoming ? op->inlinks : op->outlinks, seq.edges, resolve);
  }
}

}  // namespace blender::deg::patch
