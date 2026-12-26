/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch.hh"

#include <algorithm>
#include <string_view>
#include <tuple>

#include "BKE_lib_query.hh"
#include "DNA_action_types.h"
#include "DNA_collection_types.h"
#include "DNA_constraint_types.h"
#include "DNA_modifier_types.h"
#include "DNA_object_types.h"
#include "deg_builder_remove_noop.h"
#include "intern/depsgraph.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_operation.hh"
#include "intern/node/deg_node_time.hh"

namespace blender::deg::patch {
namespace {

/* This is an exact, process-local record, never persisted. Use field lengths, not hashes.
 * Operation ordinal is creation order. Hash table iteration order is irrelevant. */
struct Record {
  std::string &bytes;

  template<typename T> void value(const T &v)
  {
    static_assert(std::is_trivially_copyable_v<T>);
    bytes.append(reinterpret_cast<const char *>(&v), sizeof(v));
  }

  void name(std::string_view text)
  {
    value(text.size());
    bytes.append(text);
  }
};

const char *describe(Depsgraph &probe, IDNode &node, Record record, Snapshot &s)
{
  ID *id = node.id_orig;
  record.value(node.id_orig_session_uid);
  record.value(node.id_type);
  record.value(node.linked_state);
  record.value(node.is_visible_on_build);
  record.value(node.has_base);
  record.value(node.is_collection_fully_expanded);
  record.value(node.customdata_masks);
  record.value(node.eval_flags);
  record.value(node.components.size());

  if (node.id_type == ID_OB) {
    Object &ob = *id_cast<Object *>(id);
    /* Keep mode separately in the row. No stock callback captures this
     * value. The certificate below checks the resulting graph and bindings. */
    s.find(id)->shape.mode = uint32_t(ob.mode);
    record.value(ob.type);
    record.value(ob.partype);
    record.value(ob.transflag);
    record.value(BLI_listbase_count(&ob.modifiers));
    for (ModifierData &modifier : ob.modifiers) {
      /* The stock probe below records the result of every modifier and
       * constraint builder. Capture the index-to-name binding separately.
       * Links, runtime storage, error strings and padding are not inputs. */
      record.value(modifier.type);
      record.name(modifier.name);
    }
    record.value(BLI_listbase_count(&ob.constraints));
    for (bConstraint &constraint : ob.constraints) {
      record.value(constraint.type);
      record.name(constraint.name);
    }
    /* Pose and IK callbacks capture channel indices. */
    record.value(ob.pose != nullptr);
    if (ob.pose) {
      record.value(BLI_listbase_count(&ob.pose->chanbase));
      for (bPoseChannel &channel : ob.pose->chanbase)
        record.name(channel.name);
    }
  }
  if (node.id_type == ID_GR && node.is_collection_fully_expanded) {
    const auto &collection = *id_cast<Collection *>(id);
    record.value(collection.flag);
    record.value(BLI_listbase_count(&collection.gobject));
    for (const CollectionObject &member : collection.gobject) {
      record.value(member.ob->id.session_uid);
      record.value(member.light_linking.link_state);
    }
    record.value(BLI_listbase_count(&collection.children));
    for (const CollectionChild &child : collection.children) {
      record.value(child.collection->id.session_uid);
      record.value(child.light_linking.link_state);
    }
  }
  /* These callbacks capture Main. The reader can replace it across undo. */
  if (ELEM(node.id_type, ID_SO, ID_CF, ID_MC)) {
    record.value(probe.bmain);
  }

  /* Scene and normal layer membership are the editable cut, handled by the base scan.
   * Residual collection traversals pin even invisible members. */
  if (node.id_type != ID_SCE && (node.id_type != ID_GR || node.is_collection_fully_expanded)) {
    int count = 0;
    BKE_library_foreach_ID_link(
        probe.bmain,
        id,
        [&](LibraryIDLinkCallbackData *item) {
          ID *target = *item->id_pointer;
          record.value(item->cb_flag);
          record.value(target != nullptr);
          if (target) {
            record.value(target->session_uid);
            if (!target->session_uid)
              record.value(target);
            s.protected_links.append(target);
          }
          ++count;
          return IDWALK_RET_NOP;
        },
        nullptr,
        IDWALK_READONLY | IDWALK_IGNORE_EMBEDDED_ID | IDWALK_IGNORE_MISSING_OWNER_ID);
    record.value(count);
  }
  return nullptr;
}

}  // namespace

const char *seal(Depsgraph &probe, Snapshot &s)
{
  Record record{s.certificate};
  Map<const Node *, int> numbers;
  numbers.reserve(probe.operations.size() + 1);
  numbers.add_new(probe.time_source, -1);
  for (const int i : probe.operations.index_range()) {
    if (!(i & 255) && s.expired())
      return "budget";
    numbers.add_new(probe.operations[i], i);
  }
  for (IDNode *node : probe.id_nodes) {
    if (s.expired())
      return "budget";
    s.records.append_as(node->id_orig, s.certificate.size());
    if (const char *error = describe(probe, *node, record, s)) {
      s.blame(node->id_orig);
      return error;
    }
  }

  for (OperationNode *op : probe.operations) {
    if (s.expired())
      return "budget";
    ComponentNode *component = op->owner;
    ID *id = component->owner->id_orig;
    s.records.append_as(id, s.certificate.size());
    record.value(id->session_uid);
    record.value(component->type);
    record.name(component->name);
    record.value(component->get_entry_operation() == op);
    record.value(component->get_exit_operation() == op);
    record.value(op->opcode);
    record.name(op->name);
    record.value(op->name_tag);
    record.value(op->flag);
    record.value(op->is_noop());
    /* The residual rows are sealed in builder order. A reorder alone can
     * affect a first visit when flush paths converge. */
    for (bool incoming : {true, false}) {
      const auto &edges = incoming ? op->inlinks : op->outlinks;
      record.value(edges.size());
      for (Relation *edge : edges) {
        record.value(numbers.lookup(incoming ? edge->from : edge->to));
        record.value(edge->flag);
        record.name(edge->name);
      }
    }
  }
  return nullptr;
}

/* Before accepting a full baseline, require the residual builder to embed in it.
 * A plain base reached indirectly can have additional flags and layer relations
 * in the full graph. These are independently certified by the base scan. */
const char *check_probe(Depsgraph &graph, Snapshot &s)
{
  Depsgraph &probe = *s.probe;
  deg_graph_remove_unused_noops(&probe);
  Map<Node *, Node *> live;
  live.add_new(probe.time_source, graph.time_source);
  for (IDNode *node : probe.id_nodes) {
    if (s.expired())
      return "budget";
    IDNode *actual = graph.find_id_node(node->id_orig);
    if (!actual || actual->customdata_masks != node->customdata_masks ||
        actual->eval_flags != (node->eval_flags | s.demands.lookup_default(node->id_orig, 0)) ||
        actual->is_collection_fully_expanded != node->is_collection_fully_expanded ||
        (s.find(node->id_orig)->shape.kind == Kind::Opaque &&
         (actual->has_base != node->has_base || actual->linked_state != node->linked_state ||
          actual->is_visible_on_build != node->is_visible_on_build)))
    {
      s.blame(node->id_orig);
      return "opaque_mask";
    }
  }
  for (OperationNode *op : probe.operations) {
    if (s.expired())
      return "budget";
    ID *id = op->owner->owner->id_orig;
    ComponentNode *component = graph.find_id_node(id)->find_component(op->owner->type,
                                                                      op->owner->name);
    OperationNode *actual = component ?
                                component->find_operation(op->opcode, op->name, op->name_tag) :
                                nullptr;
    if (!actual || op->is_noop() != actual->is_noop()) {
      s.blame(id);
      return "opaque_operation";
    }
    live.add_new(op, actual);
  }
  using Edge = std::tuple<uintptr_t, int, std::string_view>;
  Vector<Edge, 8> expected, observed;
  for (OperationNode *op : probe.operations) {
    if (s.expired())
      return "budget";
    Node *actual = live.lookup(op);
    if (op->inlinks.is_empty())
      continue;
    expected.clear();
    observed.clear();
    for (Relation *edge : op->inlinks) {
      expected.append_as(uintptr_t(live.lookup(edge->from)), edge->flag, edge->name);
    }
    for (Relation *edge : actual->inlinks) {
      observed.append_as(uintptr_t(edge->from), edge->flag, edge->name);
    }
    std::sort(expected.begin(), expected.end());
    std::sort(observed.begin(), observed.end());
    if (!std::includes(observed.begin(), observed.end(), expected.begin(), expected.end())) {
      s.blame(op->owner->owner->id_orig);
      return "opaque_relation";
    }
  }
  return nullptr;
}

const char *opaque_difference(Snapshot &old, Snapshot &now)
{
  if (old.records.as_span() != now.records.as_span() || old.certificate != now.certificate) {
    const auto diff = std::mismatch(old.certificate.begin(),
                                    old.certificate.end(),
                                    now.certificate.begin(),
                                    now.certificate.end());
    const auto offset = diff.second - now.certificate.begin();
    for (auto [id, start] : now.records) {
      if (start > offset)
        break;
      now.culprit = id->name;
    }
    return "opaque_builder";
  }
  for (ID *id : now.protected_links) {
    if (bool(old.find(id)) != bool(now.find(id))) {
      now.culprit = id->name;
      return "opaque_link";
    }
  }
  return nullptr;
}

const char *attach(Depsgraph &graph, Snapshot &s)
{
  if (graph.has_animated_visibility)
    return "animated_visibility";
  if (graph.id_nodes.size() != s.rows.size()) {
    for (IDNode *node : graph.id_nodes) {
      if (s.expired())
        return "budget";
      if (!s.find(node->id_orig)) {
        s.blame(node->id_orig);
        return "missing_row";
      }
    }
    for (const Row &row : s.rows) {
      if (s.expired())
        return "budget";
      if (!graph.find_id_node(row.id)) {
        s.blame(row.id);
        return "extra_row";
      }
    }
    return "coverage";
  }
  for (const int i : s.rows.index_range()) {
    if (!(i & 255) && s.expired())
      return "budget";
    Row &row = s.rows[i];
    IDNode *node = graph.id_nodes[i];
    if (node->id_orig != row.id || node->id_orig_session_uid != row.shape.uid ||
        node->has_base != (row.base >= 0) ||
        (row.shape.kind == Kind::Collection &&
         (node->is_collection_fully_expanded != (row.shape.expanded || row.shape.locked) ||
          node->is_visible_on_build != row.shape.visible)) ||
        (row.shape.variable() && (node->is_visible_on_build != row.shape.visible ||
                                  node->eval_flags != s.demands.lookup_default(row.id, 0) ||
                                  node->customdata_masks != DEGCustomDataMeshMasks())))
    {
      s.blame(row.id);
      return "builder_state";
    }
    row.node = node;
    if (!node->is_visible_on_build) {
      for (ComponentNode *component : node->components.values()) {
        s.visibility.append(
            {component, component->affects_visible_id, component->possibly_affects_visible_id});
      }
    }
    if (row.base >= 0) {
      ComponentNode *component = node->find_component(NodeType::OBJECT_FROM_LAYER);
      row.flags = component ? component->find_operation(OperationCode::OBJECT_BASE_FLAGS) :
                              nullptr;
      if (!row.flags || node->linked_state != DEG_ID_LINKED_DIRECTLY) {
        s.blame(row.id);
        return "base_callback";
      }
    }
  }
  if (s.expired())
    return "budget";
  return same_physics(graph, *s.probe) ? check_probe(graph, s) : "physics_cache";
}
}  // namespace blender::deg::patch
