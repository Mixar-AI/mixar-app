/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch.hh"
#include "graph_patch_order.hh"

#include "DNA_ID.h"
#include "DNA_node_types.h"
#include "intern/depsgraph_relation.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg::patch {
namespace {
OperationNode *producer(IDNode *node)
{
  ComponentNode *component = node->find_component(
      node->id_type == ID_NT ? NodeType::NTREE_OUTPUT :
      node->id_type == ID_MA ? NodeType::SHADING : NodeType::TRANSFORM);
  return component ? component->get_exit_operation() : nullptr;
}

const char *label(const ID &source)
{
  return source.id_type() == ID_NT ? "Group Node" :
         source.id_type() == ID_MA ? "Material -> Owner Shading" : "Parent";
}

ID *destination(Relation *edge, const char *name)
{
  if (!STREQ(edge->name, name))
    return nullptr;
  return static_cast<OperationNode *>(edge->to)->owner->owner->id_orig;
}
}  // namespace

/* Match the projected live multiset before detaching any owner. A slot on a
 * shared mesh is emitted by the object user, not by the first mesh visit.
 * A residual output and an omitted flat call can therefore have identical
 * endpoints. The probe offset distinguishes their places in the traversal. */
const char *plan_owners(Snapshot &old, Snapshot &now, Plan &plan)
{
  if (plan.empty() && plan.reorder.is_empty() && old.visits.as_span() == now.visits.as_span())
    return nullptr;
  Set<Relation *> removed;
  for (Relation *edge : plan.extra_edges)
    removed.add(edge);
  auto &indices = plan.owner_indices;
  for (const OwnerVisit &entry : now.visits) {
    const int i = indices.lookup_or_add(entry.source, int(plan.owners.size()));
    if (i == plan.owners.size())
      plan.owners.append({now.find(entry.source), {}});
    plan.owners[i].visits.append(entry);
  }
  /* A wholly residual group has no omitted visits. Check it against the
   * live graph too: a change of first owner need not add or remove a tree. */
  for (IDNode *node : now.probe->id_nodes) {
    if (node->id_type != ID_NT || indices.contains(node->id_orig) ||
        id_cast<const bNodeTree *>(node->id_orig)->type != NTREE_SHADER)
      continue;
    OperationNode *op = producer(node);
    if (!op || op->outlinks.size() < 2)
      continue;
    for (Relation *edge : op->outlinks)
      if (STREQ(edge->name, "Group Node")) {
        plan.owners.append({now.find(node->id_orig), {}});
        break;
      }
  }
  for (auto &group : plan.owners) {
    if (now.expired())
      return "budget";
    Row *source = group.source;
    if (!source)
      return "owner_source";
    plan.culprit = source;
    const char *name = label(*source->id);
    const bool tree = source->id->id_type() == ID_NT;
    auto valid = [&](Relation *edge) {
      const auto *target = static_cast<const OperationNode *>(edge->to);
      return !edge->flag && (!tree || (target->opcode == OperationCode::NTREE_OUTPUT &&
                                      target->owner->owner->id_type == ID_NT));
    };
    Map<ID *, int> balance;
    if (source->node) {
      OperationNode *op = producer(source->node);
      if (!op)
        return "owner_source";
      for (Relation *edge : op->outlinks) {
        ID *to = destination(edge, name);
        /* A fully direct group has no probe offsets for other outputs.
         * Never guess where they belong among omitted group calls. */
        if (tree && !to && !group.visits.is_empty() && group.visits.first().offset < 0)
          return "group_order";
        Row *row = to ? now.find(to) : nullptr;
        if (tree && to && !row && !old.find(to))
          return "group_target";
        if (!row || !row->node || removed.contains(edge))
          continue;
        if (!valid(edge))
          return "owner_flags";
        ++balance.lookup_or_add_default(to);
      }
    }
    IDNode *node = now.probe->find_id_node(source->id);
    OperationNode *fresh = node ? producer(node) : nullptr;
    if (node && !fresh)
      return "owner_probe";
    Vector<OwnerVisit> order;
    int cursor = 0;
    auto stock_until = [&](int end) {
      if (!fresh)
        return end == -1;
      if (end < cursor || end > fresh->outlinks.size())
        return false;
      while (cursor < end) {
        Relation *edge = fresh->outlinks[cursor++];
        ID *to = destination(edge, name);
        if (!to)
          continue;
        Row *target = now.find(to);
        if (!target || !valid(edge))
          return false;
        if (target->node)
          --balance.lookup_or_add_default(to);
        order.append({source->id, to, nullptr, cursor - 1});
      }
      return true;
    };
    for (const OwnerVisit &visit : group.visits) {
      Row *user = now.find(visit.user);
      if (!user || !now.find(visit.target) || !stock_until(visit.offset))
        return "owner_slot";
      if (user->node)
        --balance.lookup_or_add_default(visit.target);
      order.append(visit);
    }
    if (fresh && !stock_until(fresh->outlinks.size()))
      return "owner_tail";
    for (int count : balance.values())
      if (count)
        return "owner_count";
    if (fresh)
      group.projected_size = fresh->outlinks.size() + group.visits.size();
    group.visits = std::move(order);
  }
  plan.culprit = nullptr;
  return nullptr;
}

/* Resolve only live pointers, after both the unit and direct builders have
 * emitted their incidences. Each duplicate consumes its own relation. */
void publish_owners(const Plan &plan)
{
  for (const auto &group : plan.owners) {
    if (group.visits.size() < 2 && group.projected_size < 0)
      continue;
    OperationNode *op = producer(group.source->node);
    const char *name = label(*group.source->id);
    Map<ID *, Vector<Relation *, 2>> slots;
    for (Relation *edge : op->outlinks)
      if (ID *to = destination(edge, name))
        slots.lookup_or_add_default(to).append(edge);
    /* With a complete projection, offsets also locate visits relative to
     * fixed outputs such as synchronization. Keep any other direct pass's
     * slots in place if it contributes edges omitted by the probe. */
    if (group.projected_size == op->outlinks.size()) {
      Node::Relations order;
      order.resize(group.projected_size, nullptr);
      int direct = 0;
      for (const OwnerVisit &visit : group.visits) {
        order[visit.offset + direct] = slots.lookup(visit.target).pop_last();
        direct += visit.user != nullptr;
      }
      int next = 0;
      for (Relation *edge : op->outlinks) {
        if (destination(edge, name))
          continue;
        while (order[next])
          ++next;
        order[next++] = edge;
      }
      op->outlinks = std::move(order);
      continue;
    }
    int i = 0;
    for (Relation *&edge : op->outlinks)
      if (destination(edge, name))
        edge = slots.lookup(group.visits[i++].target).pop_last();
    BLI_assert(i == group.visits.size());
  }
}
}  // namespace blender::deg::patch
