/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch.hh"

#include <algorithm>
#include <deque>
#include <string_view>
#include <tuple>

#include "DNA_object_types.h"
#include "intern/depsgraph_relation.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg::patch {
namespace {
using Mapping = Map<const Node *, const Node *>;
using Edge = std::tuple<uintptr_t, int, std::string_view>;

/* Adjacency order is checked except for the independent fan-outs below.
 * Their consumers read named ID fields or indexed DNA arrays, never an edge
 * position. Scheduling counts prerequisites. Visibility is checked after
 * propagation and same_flush checks first-visit effects. Only collection
 * membership fan-ins may move. Hierarchy and collection geometry have no
 * callback. Multiplicity still matters. Neither cyclic edges nor user-only
 * edges are interchangeable. */
bool independent(const Relation &edge, bool incoming, const Snapshot &s)
{
  if (edge.flag & (RELATION_FLAG_CYCLIC | RELATION_FLAG_FLUSH_USER_EDIT_ONLY))
    return false;
  /* A stack input is consumed by named modifier, constraint or driver
   * callbacks. Only its fan-out can move, never the owner's input order. */
  if (!incoming && edge.from->type == NodeType::OPERATION && edge.to->type == NodeType::OPERATION)
  {
    ID *owner = static_cast<const OperationNode *>(edge.to)->owner->owner->id_orig;
    ID *source = static_cast<const OperationNode *>(edge.from)->owner->owner->id_orig;
    if (const StackInputs *inputs = s.inputs.lookup_ptr(owner))
      if (source->id_type() == ID_OB && inputs->targets.contains(id_cast<Object *>(source)) &&
          s.rows[s.index.find(owner)].shape.variable())
        return true;
  }
  const std::string_view label(edge.name);
  const bool member = label == "Collection Geometry" ||
                      label == "Collection -> Object hierarchy" || label == "Collection hierarchy";
  if (!member &&
      (incoming ||
       !(label == "Material -> Owner Shading" || label == "Parent" ||
         label == "View Layer flags to Object" || label == "Copy-on-Eval Relation" ||
         label == "Object Geometry Base Data" || label == "Geometry Shading -> Object Shading" ||
         label == "Eval Order" || label == "Data Selection -> Object Selection" ||
         label == "Action -> Animation" || label == "Group Node" || label == "Image -> Node" ||
         label == "Nodes Modifier" || label == "Dupligroup" || label == "Instance -> Instancer" ||
         label == "TimeSrc -> Animation" || label == "TimeSrc -> Node")))
    return false;
  if (edge.to->type != NodeType::OPERATION)
    return false;
  const auto *to = static_cast<const OperationNode *>(edge.to);
  const int i = s.index.find(to->owner->owner->id_orig);
  return i >= 0 && s.rows[i].shape.variable();
}

bool same_edges(const Node &a,
                const Node &b,
                const Mapping &mapping,
                bool incoming,
                const Snapshot &s,
                bool &reordered)
{
  const auto &first = incoming ? a.inlinks : a.outlinks;
  const auto &second = incoming ? b.inlinks : b.outlinks;
  if (first.size() != second.size())
    return false;
  Vector<Edge, 8> left, right;
  int64_t fixed = 0, position = 0;
  for (Relation *edge : first) {
    const Node *neighbor = mapping.lookup_default(incoming ? edge->from : edge->to, nullptr);
    if (!neighbor || (incoming ? edge->to : edge->from) != &a)
      return false;
    const Relation *at = second[position++];
    reordered |= neighbor != (incoming ? at->from : at->to) || edge->flag != at->flag ||
                 !STREQ(edge->name, at->name);
    if (independent(*edge, incoming, s))
      left.append_as(uintptr_t(neighbor), edge->flag, edge->name);
    else {
      while (fixed < second.size() && independent(*second[fixed], incoming, s))
        ++fixed;
      if (fixed == second.size())
        return false;
      const Relation *other = second[fixed++];
      if ((incoming ? other->from : other->to) != neighbor || edge->flag != other->flag ||
          !STREQ(edge->name, other->name))
        return false;
    }
  }
  for (Relation *edge : second) {
    if ((incoming ? edge->to : edge->from) != &b)
      return false;
    if (independent(*edge, incoming, s))
      right.append_as(uintptr_t(incoming ? edge->from : edge->to), edge->flag, edge->name);
  }
  std::sort(left.begin(), left.end());
  std::sort(right.begin(), right.end());
  return left.as_span() == right.as_span();
}

/* A plain OR at a join is commutative, but Blender forwards USER_MODIFIED
 * only on the first visit. Replay flush_schedule_children in scratch storage
 * with the same entry order on both graphs. Compare reachability, final user
 * bits and the bits actually forwarded. Equal visits imply identical component
 * tagging. Bones can also enqueue an implicit pose operation. */
bool same_flush(Depsgraph &g, const Mapping &mapping)
{
  enum : uint8_t { Scheduled = 1, User = 2, Forwarded = 4 };
  using Op = const OperationNode *;
  auto mapped = [&](Op op) { return static_cast<Op>(mapping.lookup(op)); };
  auto replay = [&](bool reference) {
    Map<Op, uint8_t> flags;
    std::deque<Op> queue;
    Set<ComponentNode *> pose;
    for (Op entry : g.entry_tags) {
      Op op = reference ? mapped(entry) : entry;
      flags.add_new(op, Scheduled);
      queue.push_back(op);
    }
    while (!queue.empty()) {
      Op op = queue.front();
      queue.pop_front();
      while (op) {
        if (op->owner->type == NodeType::BONE) {
          auto *component = op->owner->owner->find_component(NodeType::EVAL_POSE);
          if (pose.add(component)) {
            Op entry = component->get_entry_operation();
            flags.lookup_or_add(entry, 0);
            queue.push_front(entry);
          }
        }
        else if (op->owner->type == NodeType::EVAL_POSE)
          pose.add(op->owner);
        const bool user = (flags.lookup(op) & User) || (op->flag & DEPSOP_FLAG_USER_MODIFIED);
        if (user)
          flags.lookup(op) |= Forwarded;
        Op next = nullptr;
        for (const Relation *edge : op->outlinks) {
          if ((edge->flag & RELATION_FLAG_NO_FLUSH) ||
              (!user && (edge->flag & RELATION_FLAG_FLUSH_USER_EDIT_ONLY)))
            continue;
          Op child = static_cast<Op>(edge->to);
          uint8_t &bits = flags.lookup_or_add(child, 0);
          if (user)
            bits |= User;
          if (bits & Scheduled)
            continue;
          bits |= Scheduled;
          if (next)
            queue.push_front(child);
          else
            next = child;
        }
        op = next;
      }
    }
    return flags;
  };
  if (g.entry_tags.is_empty())
    return true;
  const auto live = replay(false), expected = replay(true);
  if (live.is_empty() || live.size() != expected.size())
    return false;
  for (auto item : live.items())
    if (item.value != expected.lookup_default(mapped(item.key), 0))
      return false;
  return true;
}

}  // namespace

bool independent_output(const Relation &edge, const Snapshot &s)
{
  return independent(edge, false, s);
}

const char *compare_adjacency(Depsgraph &g,
                              const Depsgraph &ref,
                              const Snapshot &s,
                              const Map<const Node *, const Node *> &mapping,
                              ID *&bad)
{
  bool reordered = false;
  for (auto entry : mapping.items()) {
    for (bool incoming : {true, false}) {
      if (same_edges(*entry.key, *entry.value, mapping, incoming, s, reordered))
        continue;
      const auto &actual = incoming ? entry.key->inlinks : entry.key->outlinks;
      const auto &expected = incoming ? entry.value->inlinks : entry.value->outlinks;
      const char *opcode = "time";
      if (entry.key->type == NodeType::OPERATION) {
        const auto *op = static_cast<const OperationNode *>(entry.key);
        bad = op->owner->owner->id_orig;
        opcode = operationCodeAsString(op->opcode);
      }
      /* Classify after failure only. Never accept a permutation here. */
      Vector<Edge> a, b;
      for (const Relation *edge : actual)
        a.append_as(uintptr_t(mapping.lookup_default(incoming ? edge->from : edge->to, nullptr)),
                    edge->flag,
                    edge->name);
      for (const Relation *edge : expected)
        b.append_as(uintptr_t(incoming ? edge->from : edge->to), edge->flag, edge->name);
      int i = 0;
      while (i < a.size() && i < b.size() && a[i] == b[i])
        ++i;
      fprintf(stderr,
              "MIXAR_GRAPH operation=%s side=%s index=%d count=%lld expected_count=%lld "
              "edge='%s' expected_edge='%s'\n",
              opcode,
              incoming ? "in" : "out",
              i,
              (long long)a.size(),
              (long long)b.size(),
              i < a.size() ? actual[i]->name : "-",
              i < b.size() ? expected[i]->name : "-");
      std::sort(a.begin(), a.end());
      std::sort(b.begin(), b.end());
      return a.as_span() == b.as_span() ? "relation_order" : "relation";
    }
  }
  if (reordered && (g.patch_visibility_cycle || !same_flush(g, mapping)))
    return "relation_order";

  /* Equal active graphs could still resurrect different edges on a later
   * patch. Compare dormant inputs in removal order, including swap slots. */
  if (g.patch_pruned.size() != ref.patch_pruned.size())
    return "pruned_count";
  for (const auto &item : g.patch_pruned.items()) {
    bad = item.key->owner->id_orig;
    const auto &links = item.value;
    const Node *target = mapping.lookup_default(links.first().edge->to, nullptr);
    if (!target || target->type != NodeType::OPERATION)
      return "pruned_target";
    const auto *expected = ref.patch_pruned.lookup_ptr(
        static_cast<const OperationNode *>(target)->owner);
    if (!expected || links.size() != expected->size())
      return "pruned_inputs";
    for (int i : links.index_range()) {
      const PrunedLink &a = links[i], &b = (*expected)[i];
      if (a.input != b.input || a.output != b.output ||
          mapping.lookup_default(a.edge->from, nullptr) != b.edge->from ||
          mapping.lookup_default(a.edge->to, nullptr) != b.edge->to ||
          a.edge->flag != b.edge->flag || !STREQ(a.edge->name, b.edge->name))
        return "pruned_relation";
    }
  }
  bad = nullptr;
  return nullptr;
}

}  // namespace blender::deg::patch
