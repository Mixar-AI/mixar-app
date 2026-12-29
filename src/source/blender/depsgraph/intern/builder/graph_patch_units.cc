/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch.hh"

#include "graph_patch_order.hh"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <string_view>
#include <tuple>

#include "BKE_idtype.hh"
#include "DNA_scene_types.h"
#include "deg_builder_remove_noop.h"
#include "intern/depsgraph_relation.hh"
#include "intern/eval/deg_eval_visibility.h"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"
#include "intern/node/deg_node_time.hh"

namespace blender::deg::patch {
namespace {

/* Resolve a builder operation in the other graph. Never dereference a
 * departed original. The caller checks the enclosing owner's identity. */
OperationNode *resolve(IDNode *node, const OperationNode &op)
{
  ComponentNode *component = node ? node->find_component(op.owner->type, op.owner->name) : nullptr;
  return component ? component->find_operation(op.opcode, op.name, op.name_tag) : nullptr;
}

bool arriving(const Plan &plan, const OperationNode &op)
{
  return plan.arriving.contains(op.owner->owner->id_orig_session_uid);
}

/* Reconstruct the unpruned output before any edit. Crossings into the unit
 * use the probe relation as a token until its copy exists in the live arena. */
bool plan_outputs(Depsgraph &g, Snapshot &now, Plan &plan, Node &fresh, Node &live)
{
  using Key = std::tuple<uintptr_t, int, std::string_view>;
  OrderedSlots<Key, Relation *> slots;
  auto refuse = [](const char *side, Relation *edge) {
    const char *trace = std::getenv("MIXAR_DEG_TRACE");
    if (trace && STREQ(trace, "1")) {
      auto *target = static_cast<OperationNode *>(edge->to);
      std::fprintf(stderr,
                   "MIXAR_DEG_BOUNDARY side=%s target_uid=%u operation=%s label='%s' flags=%d\n",
                   side, unsigned(target->owner->owner->id_orig_session_uid),
                   operationCodeAsString(target->opcode), edge->name, int(edge->flag));
    }
    return false;
  };
  /* The probe omits flat object users, even when their mesh is also
   * reached by a residual object. Reserve those exact occurrences before
   * matching the rest. Removed mesh slot blocks cannot be reused. */
  Map<ID *, int> direct;
  Set<Relation *> discarded;
  if (live.type == NodeType::OPERATION &&
      static_cast<OperationNode &>(live).opcode == OperationCode::MATERIAL_UPDATE)
  {
    ID *id = static_cast<OperationNode &>(live).owner->owner->id_orig;
    if (const int *index = plan.owner_indices.lookup_ptr(id)) {
      for (const OwnerVisit &visit : plan.owners[*index].visits)
        if (visit.user && now.find(visit.user)->node)
          ++direct.lookup_or_add_default(visit.target);
    }
    for (Relation *edge : plan.extra_edges)
      if (edge->from == &live)
        discarded.add(edge);
  }
  auto add = [&](Relation *edge) {
    auto *target = static_cast<OperationNode *>(edge->to);
    IDNode *owner = target->owner->owner;
    if (plan.departing.contains(owner->id_orig_session_uid) || discarded.contains(edge))
      return true;
    if (!edge->flag && STREQ(edge->name, "Material -> Owner Shading"))
      if (int *count = direct.lookup_ptr(owner->id_orig); count && *count > 0) {
        --*count;
        return true;
      }
    if (!now.records.contains(owner->id_orig)) {
      /* Only independently rebuilt flat fan-outs may be interleaved. */
      Row *row = now.find(owner->id_orig);
      return !row || !row->node || (row->node == owner && independent_output(*edge, now)) ||
             refuse("fixed_flat", edge);
    }
    slots.add({uintptr_t(target), edge->flag, edge->name}, edge);
    return true;
  };
  for (Relation *edge : live.outlinks)
    if (!add(edge))
      return false;
  if (live.type == NodeType::OPERATION) {
    auto *op = static_cast<OperationNode *>(&live);
    if (const auto *links = g.patch_pruned.lookup_ptr(op->owner))
      for (const PrunedLink &link : *links)
        if (link.edge->from == op && !add(link.edge))
          return false;
  }
  Plan::Fanout sequence{&live, {}};
  for (Relation *edge : fresh.outlinks) {
    auto *target = static_cast<OperationNode *>(edge->to);
    Relation *slot = edge;
    if (!arriving(plan, *target)) {
      Row *row = now.find(target->owner->owner->id_orig);
      OperationNode *mapped = row ? resolve(row->node, *target) : nullptr;
      if (!mapped || !slots.take({uintptr_t(mapped), edge->flag, edge->name}, slot))
        return refuse(mapped ? "probe_only" : "unmapped", edge);
    }
    sequence.order.append(slot);
  }
  if (!slots.empty())
    return refuse("live_only", slots.first());
  plan.fanouts.append(std::move(sequence));
  return true;
}

}  // namespace

const char *prepare_units(Depsgraph &g, Snapshot &now, Plan &plan)
{
  if (plan.arriving.is_empty() && plan.departing.is_empty() && plan.reorder.is_empty() &&
      !plan.reorder_time)
    return nullptr;
  Depsgraph &probe = *now.probe;
  if (probe.patch_scene_binding != &g.scene_cow->id || !g.light_linking_cache.empty() ||
      !probe.light_linking_cache.empty() || !same_physics(g, probe))
    return "unit_cache";

  /* The only supported residual cut has retained producers. Outgoing
   * collection geometry and incoming hierarchy are owned by the ledger.
   * A retained builder cannot lose an input under an unchanged certificate. */
  bool time_boundary = plan.reorder_time;
  for (OperationNode *fresh : plan.reorder) {
    Row *row = now.find(fresh->owner->owner->id_orig);
    OperationNode *live = resolve(row->node, *fresh);
    if (!live)
      return "output_source";
    plan.boundary.add(fresh, live);
  }
  for (const Row *row : plan.removed) {
    if (!plan.departing.contains(row->shape.uid))
      continue;
    for (ComponentNode *component : row->node->components.values()) {
      for (OperationNode *op : component->operations) {
        for (Relation *edge : op->inlinks) {
          if (edge->from->type == NodeType::TIMESOURCE) {
            time_boundary = true;
            continue;
          }
          auto *source = static_cast<OperationNode *>(edge->from);
          IDNode *owner = source->owner->owner;
          if (plan.departing.contains(owner->id_orig_session_uid) ||
              STREQ(edge->name, "Collection -> Object hierarchy"))
            continue;
          Row *input = now.find(owner->id_orig);
          if (!input || input->node != owner)
            return "unit_producer";
          OperationNode *fresh = resolve(probe.find_id_node(owner->id_orig), *source);
          if (!fresh)
            return "unit_operation";
          plan.boundary.add(fresh, source);
        }
      }
    }
  }
  for (Row *row : plan.added) {
    if (!plan.arriving.contains(row->shape.uid))
      continue;
    IDNode *node = probe.find_id_node(row->id);
    if (!node || node->id_orig_session_uid != row->shape.uid ||
        node->has_base != (row->base >= 0) || g.find_id_node(row->id))
      return "unit_identity";
    if (row->base >= 0) {
      ComponentNode *layer = node->find_component(NodeType::OBJECT_FROM_LAYER);
      row->flags = layer ? layer->find_operation(OperationCode::OBJECT_BASE_FLAGS) : nullptr;
      if (!row->flags || node->linked_state != DEG_ID_LINKED_DIRECTLY)
        return "unit_base";
    }
    /* Direct users may see these IDs during their own append. */
    plan.retained_inputs.append(row->id);
  }
  for (OperationNode *op : probe.operations) {
    if (!arriving(plan, *op))
      continue;
    if (now.expired())
      return "budget";
    plan.incoming_ops.append(op);
    for (Relation *edge : op->outlinks) {
      if ((edge->flag & RELATION_FLAG_CYCLIC) || edge->to->type != NodeType::OPERATION ||
          !arriving(plan, *static_cast<OperationNode *>(edge->to)))
        return "unit_consumer";
    }
    for (Relation *edge : op->inlinks) {
      if (edge->from == probe.time_source) {
        time_boundary = true;
        continue;
      }
      auto *source = static_cast<OperationNode *>(edge->from);
      if (arriving(plan, *source))
        continue;
      Row *input = now.find(source->owner->owner->id_orig);
      OperationNode *live = input ? resolve(input->node, *source) : nullptr;
      if (!live || (edge->flag & (RELATION_FLAG_CYCLIC | RELATION_FLAG_FLUSH_USER_EDIT_ONLY)))
        return "unit_input";
      plan.boundary.add(source, live);
    }
  }
  if (time_boundary && !plan_outputs(g, now, plan, *probe.time_source, *g.time_source))
    return "unit_time";
  for (auto item : plan.boundary.items()) {
    if (now.expired())
      return "budget";
    auto *source = static_cast<OperationNode *>(item.value);
    /* The residual view omits flat users. Its complete order comes from
     * the direct base pass and is validated with the layer ledger. */
    if (source->opcode == OperationCode::VIEW_LAYER_EVAL)
      continue;
    if (g.patch_visibility_cycle && (!plan.arriving.is_empty() || !plan.departing.is_empty()))
      return "unit_visibility_cycle";
    plan.refresh_visibility |= !plan.arriving.is_empty() || !plan.departing.is_empty();
    if (!plan_outputs(g, now, plan, *item.key, *item.value)) {
      now.blame(source->owner->owner->id_orig);
      now.mismatch = operationCodeAsString(source->opcode);
      return "unit_boundary";
    }
  }
  return nullptr;
}

/* Adopt the stock builder's unfinalized nodes, operations and COW shells.
 * Their only external callback binding is the displayed Scene. Relations
 * belong to a different arena, so copy each once and preserve both orders.
 * No pointer into the probe's allocator may survive the press. */
void install_units(Depsgraph &g, Snapshot &now, const Plan &plan)
{
  if (plan.arriving.is_empty() && plan.fanouts.is_empty())
    return;
  Depsgraph &probe = *now.probe;
  probe.id_nodes.remove_if([&](IDNode *node) {
    if (!plan.arriving.contains(node->id_orig_session_uid))
      return false;
    Row &row = *now.find(node->id_orig);
    row.node = node;
    row.old_base = row.base;
    node->eval_flags |= now.demands.lookup_default(row.id, 0);
    g.id_nodes.append(node);
    g.id_hash.add_new(row.id, node);
    g.id_type_exist[BKE_idtype_idcode_to_index(node->id_type)] = 1;
    probe.id_hash.remove(row.id);
    return true;
  });

  Map<Relation *, Relation *> copied;
  for (OperationNode *op : plan.incoming_ops) {
    g.operations.append(op);
    for (Relation *&edge : op->inlinks) {
      Node *from = edge->from == probe.time_source ? g.time_source :
                                                    plan.boundary.lookup_default(edge->from, edge->from);
      Relation *copy = g.recycled_relations.is_empty() ?
                           g.build_allocator.construct<Relation>(from, op, edge->name).release() :
                           std::construct_at(g.recycled_relations.pop_last(), from, op, edge->name);
      copy->flag = edge->flag;
      if (from == plan.view) {
        touch_component(g, from);
        plan.view_slots[now.find(op->owner->owner->id_orig)->base] = copy;
      }
      copied.add_new(edge, copy);
      edge = copy;
    }
  }
  for (OperationNode *op : plan.incoming_ops)
    for (Relation *&edge : op->outlinks)
      edge = copied.lookup(edge);
  for (const Plan::Fanout &sequence : plan.fanouts) {
    Node *source = sequence.live;
    touch_component(g, source);
    for (Relation *slot : sequence.order)
      if (Relation **copy = copied.lookup_ptr(slot))
        source->outlinks.append(*copy);
    publish_slots<Set<Relation *>>(source->outlinks, sequence.order, [&](Relation *slot) {
      return copied.lookup_default(slot, slot);
    });
  }
}

/* Expose just the new DAG to the stock backward pass. Boundary sources are already visible.
 * Install checked outgoing collection edges after visibility and before noop pruning. */
void finish_append(Depsgraph &g, const Plan &plan)
{
  Set<IDNode *> created;
  Vector<std::pair<OperationNode *, Node::Relations>> boundary;
  for (IDNode *node : g.id_nodes)
    created.add(node);
  for (OperationNode *op : g.operations) {
    auto external = [&](Relation *edge) {
      return edge->from->type == NodeType::OPERATION &&
             !created.contains(static_cast<OperationNode *>(edge->from)->owner->owner);
    };
    if (std::any_of(op->inlinks.begin(), op->inlinks.end(), external)) {
      /* Keep the original input order across the temporary cut. In particular,
       * a retained parent can precede a new local transform prerequisite. */
      boundary.append_as(op, op->inlinks);
      op->inlinks.remove_if(external);
    }
  }
  const bool existing_cycle = g.patch_visibility_cycle;
  deg_graph_flush_visibility_flags(&g);
  g.patch_visibility_cycle |= existing_cycle;
  /* The operation bit is sticky and also crosses NO_VISIBILITY_CHANGE.
   * Close any newly exposed path into the retained DAG. Collection sinks
   * are checked by boundary() to have this bit clear. */
  Vector<OperationNode *> pending;
  for (auto &[op, inputs] : boundary) {
    op->inlinks = std::move(inputs);
    if (op->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY)
      pending.append(op);
  }
  while (!pending.is_empty()) {
    OperationNode *op = pending.pop_last();
    if (op->owner->type == NodeType::SYNCHRONIZATION)
      continue;
    for (Relation *edge : op->inlinks) {
      if (edge->from->type != NodeType::OPERATION)
        continue;
      auto *parent = static_cast<OperationNode *>(edge->from);
      if (!(parent->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY)) {
        parent->flag |= DEPSOP_FLAG_AFFECTS_VISIBILITY;
        pending.append(parent);
      }
    }
  }
  add_collection_geometry(g, plan);
  deg_graph_remove_unused_noops(&g);
}

/* A shared producer can lose its last promotion. Replay the stock visibility
 * pass over the restored, unpruned graph. Only VISIBILITY components seed
 * the operation bit. No other retained metadata is reset here. */
void refresh_unit_visibility(Depsgraph &g, Snapshot &now, const Plan &plan)
{
  add_collection_geometry(g, plan);
  Vector<Node *> dormant;
  for (const auto &links : g.patch_pruned.values())
    dormant.append(links.first().edge->to);
  for (Node *node : dormant)
    touch_component(g, node);
  for (OperationNode *op : g.operations)
    if (op->owner->type != NodeType::VISIBILITY)
      op->flag &= ~DEPSOP_FLAG_AFFECTS_VISIBILITY;
  deg_graph_flush_visibility_flags(&g);
  deg_graph_remove_unused_noops(&g);
  now.visibility.clear();
}
}  // namespace blender::deg::patch
