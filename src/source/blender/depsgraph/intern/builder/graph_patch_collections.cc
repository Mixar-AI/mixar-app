/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch.hh"

#include <algorithm>

#include "intern/depsgraph_relation.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg::patch {
namespace {

using Pair = std::pair<ID *, ID *>;

const char *label(LinkKind kind)
{
  if (kind == LinkKind::Member)
    return "Collection -> Object hierarchy";
  return kind == LinkKind::Geometry ? "Collection Geometry" : "Collection hierarchy";
}

int flags(LinkKind kind)
{
  return kind == LinkKind::Hierarchy ? RELATION_CHECK_BEFORE_ADD : 0;
}

OperationNode *endpoint(IDNode *node, LinkKind kind, bool source)
{
  if (kind != LinkKind::Geometry) {
    ComponentNode *hierarchy = node->find_component(NodeType::HIERARCHY);
    if (!hierarchy)
      return nullptr;
    return source ? hierarchy->get_exit_operation() : hierarchy->get_entry_operation();
  }
  const bool object = node->id_type == ID_OB;
  ComponentNode *component = node->find_component(object ? NodeType::INSTANCING :
                                                           NodeType::GEOMETRY);
  return component ? component->find_operation(object ? OperationCode::INSTANCE_GEOMETRY :
                                                        OperationCode::GEOMETRY_EVAL_DONE) :
                     nullptr;
}

/* CollectionCounts are indexed by (member, container). Geometry flows up, hierarchy
 * flows down. A layer and an instance can each contribute a hierarchy edge.
 * A child and two nested instances can contribute three geometry edges. */
class Ledger {
  Map<Pair, CollectionCounts> changes;
  Snapshot &old, &now;
  Plan &plan;

  void primary(const Row &row, int sign)
  {
    count_primary(row.shape, sign, [&](const void *id) -> CollectionCounts & {
      return changes.lookup_or_add_default(
          {row.id, const_cast<ID *>(static_cast<const ID *>(id))});
    });
  }

  void extras(Snapshot &s, int sign)
  {
    Set<Pair> seen;
    count_secondary(
        s,
        sign,
        [&](Pair pair) -> CollectionCounts * {
          if (sign < 0 && !retained(pair))
            return nullptr;
          return &changes.lookup_or_add_default(pair);
        },
        [&](Pair pair) { return seen.add(pair); });
  }

  /* Edges into the cut participate in local visibility. Publish edges
   * out of the cut only after the local pass has counted outgoing links. */
  bool change(ID *from, ID *to, LinkKind kind, int count)
  {
    if (!count)
      return true;
    Row *source = now.find(from), *sink = now.find(to);
    const bool retained = source && sink && source->node && sink->node;
    if (!retained && count < 0)
      return true; /* detach() removes every incidence of a departed endpoint. */
    if (!source || !sink)
      return false;
    plan.culprit = source;
    if (kind == LinkKind::Geometry && !sink->shape.variable())
      return false;
    if (source->node && !endpoint(source->node, kind, true))
      return false;
    OperationNode *target = sink->node ? endpoint(sink->node, kind, false) : nullptr;
    if (sink->node && (!target || (target->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY)))
      return false;
    if (source->node || sink->node) {
      /* Edges crossing the local visibility pass must be neutral. A dark
       * source may only feed a dark, unpromoted component. */
      const bool visible = source->node ? source->node->is_visible_on_build :
                                          source->shape.visible;
      if (!visible && (target ? target->owner->possibly_affects_visible_id : sink->shape.visible))
        return false;
    }
    if (count > 0) {
      while (count--)
        plan.links.append({source, sink, kind});
      return true;
    }

    OperationNode *start = endpoint(source->node, kind, true);
    const auto &list = start->outlinks.size() < target->inlinks.size() ? start->outlinks :
                                                                         target->inlinks;
    for (Relation *edge : list) {
      if (edge->from != start || edge->to != target || edge->flag != flags(kind) ||
          !STREQ(edge->name, label(kind)))
        continue;
      plan.extra_edges.append(edge);
      if (++count == 0)
        return true;
    }
    return false;
  }

 public:
  Ledger(Snapshot &old, Snapshot &now, Plan &plan) : old(old), now(now), plan(plan) {}

  const char *prepare()
  {
    /* Only changed primary memberships need map storage. Each surviving
     * replacement is visited once, even if also queued by a consumer. */
    for (const Row *row : plan.membership_changes) {
      Row *next = now.find(row->id);
      if (next->node) {
        primary(*row, -1);
        primary(*next, 1);
      }
    }
    for (const Row *row : plan.added)
      primary(*row, 1);
    extras(now, 1);
    extras(old, -1);
    for (auto item : changes.items()) {
      auto [member, owner] = item.key;
      CollectionCounts &c = item.value;
      if (now.expired())
        return "budget";
      if (!change(owner, member, LinkKind::Member, c.member) ||
          !change(member, owner, LinkKind::Geometry, c.geometry) ||
          !change(owner, member, LinkKind::Hierarchy, c.hierarchy))
        return "collection_boundary";
    }
    /* No outgoing geometry may escape into a retained opaque consumer. */
    for (const Row *row : plan.removed) {
      if (!ELEM(row->node->id_type, ID_OB, ID_GR))
        continue;
      /* Losing a promoted user can turn off a retained dark predecessor.
       * This includes removal of the last instance of a hidden collection. */
      for (LinkKind kind : {LinkKind::Member, LinkKind::Geometry}) {
        if (kind == LinkKind::Geometry && row->node->id_type != ID_GR)
          continue;
        OperationNode *sink = endpoint(row->node, kind, false);
        if (!sink || !sink->owner->possibly_affects_visible_id)
          continue;
        for (Relation *edge : sink->inlinks) {
          if (edge->from->type != NodeType::OPERATION)
            continue;
          IDNode *source = static_cast<OperationNode *>(edge->from)->owner->owner;
          Row *input = now.find(source->id_orig);
          if (input && input->node && !source->is_visible_on_build) {
            plan.culprit = input;
            return "collection_visibility";
          }
        }
      }
      OperationNode *source = endpoint(row->node, LinkKind::Geometry, true);
      if (!source)
        continue;
      for (Relation *edge : source->outlinks) {
        if (edge->to->type != NodeType::OPERATION || !STREQ(edge->name, "Collection Geometry"))
          continue;
        auto *target = static_cast<OperationNode *>(edge->to);
        Row *owner = now.find(target->owner->owner->id_orig);
        if (owner && owner->node) {
          plan.culprit = row;
          if (!owner->shape.variable() || edge->flag ||
              (target->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY) ||
              (!row->shape.visible && target->owner->possibly_affects_visible_id))
            return "collection_sink";
          plan.departing_geometry.add(edge);
        }
      }
    }
    plan.culprit = nullptr;
    return nullptr;
  }

  bool retained(Pair pair)
  {
    Row *a = now.find(pair.first), *b = now.find(pair.second);
    return a && a->node && b && b->node;
  }
};
void connect(Depsgraph &g, const CollectionLink &link)
{
  OperationNode *sink = endpoint(link.target->node, link.kind, false);
  link.edge = g.add_new_relation(endpoint(link.source->node, link.kind, true),
                     sink, label(link.kind), flags(link.kind));
  /* Stock builds layer membership before the copy pass. A retained
   * hierarchy already has its copy prerequisite, including on objects
   * reached by the residual builder. Keep it after the new memberships. */
  if ((!link.target->rebuilding || link.target->shape.unit) && link.kind != LinkKind::Geometry) {
    restore_slot_order(
        sink->inlinks,
        [&](Relation *edge) { return STREQ(edge->name, label(link.kind)); },
        [](Relation *edge) { return STREQ(edge->name, "Copy-on-Eval Dependency"); });
  }
}
}  // namespace

const char *plan_collections(Snapshot &old, Snapshot &now, Plan &plan)
{
  if (const char *reason = Ledger(old, now, plan).prepare())
    return reason;
  return plan_layer_order(old, now, plan);
}

void add_memberships(Depsgraph &g, const Plan &plan)
{
  for (const CollectionLink &link : plan.links)
    if (link.target->rebuilding)
      connect(g, link);
}

void add_collection_geometry(Depsgraph &g, const Plan &plan)
{
  for (const CollectionLink &link : plan.links)
    if (!link.target->rebuilding)
      connect(g, link);
  publish_layer_order(plan);
}
}  // namespace blender::deg::patch
