/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch.hh"
#include "graph_patch_boundary.hh"

#include <algorithm>
#include <string_view>
#include <tuple>

#include "BKE_lib_query.hh"
#include "DNA_action_types.h"
#include "DNA_collection_types.h"
#include "DNA_constraint_types.h"
#include "DNA_modifier_types.h"
#include "DNA_key_types.h"
#include "DNA_mesh_types.h"
#include "DNA_material_types.h"
#include "DNA_object_types.h"
#include "deg_builder_cycle.h"
#include "deg_builder_remove_noop.h"
#include "intern/depsgraph.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_operation.hh"
#include "intern/node/deg_node_time.hh"

namespace blender::deg::patch {
namespace {

/* This is an exact, process-local record, never persisted. Use field lengths, not hashes.
 * Preserve ordered DNA inputs independently of graph adjacency. */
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
    Row &row = *s.find(id);
    row.shape.mode = uint32_t(ob.mode);
    if (row.shape.kind == Kind::Opaque && ob.type == OB_MESH && ob.data &&
        ob.data->id_type() == ID_ME)
    {
      const Mesh &mesh = *id_cast<Mesh *>(ob.data);
      row.opaque_inputs = 1 | (int(animation(ob.adt)) << 1) |
                          (int(animation(mesh.adt)) << 2) |
                          (int(mesh.key && animation(mesh.key->adt)) << 3) |
                          (int(!ob.constraints.is_empty()) << 4) |
                          (int(ob.parent != nullptr) << 5) |
                          (int(id->lib || id->override_library) << 6) |
                          (int(!ob.particlesystem.is_empty()) << 7);
      if (const ModifierData *md = ob.modifiers.first())
        row.first_modifier = uint16_t(md->type);
    }
    record.value(ob.type);
    record.value(ob.parent ? int(ob.partype) : 0);
    record.value(int(ob.transflag & OB_DUPLI));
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
          /* material_foreach_id visits the current texture paint slot
           * when the UI has built the cache. The shader builder follows
           * the actual image sockets, independently recorded on the tree. */
          if (node.id_type == ID_MA) {
            const auto *slot = id_cast<Material *>(id)->texpaintslot;
            if (slot && static_cast<const void *>(item->id_pointer) == &slot->ima)
              return IDWALK_RET_NOP;
          }
          ID *target = *item->id_pointer;
          /* Runtime node owner caches and collection reverse-parent
           * lists create no builder edges. Forward links stay ordered. */
          if ((item->cb_flag & IDWALK_CB_LOOPBACK) &&
              !(item->cb_flag & IDWALK_CB_OVERRIDE_LIBRARY_HIERARCHY_ROOT) &&
              ((node.id_type == ID_NT && (!target || target == id)) ||
               (node.id_type == ID_GR && target && target->id_type() == ID_GR)))
            return IDWALK_RET_NOP;
          record.value(item->cb_flag);
          record.value(target != nullptr);
          if (target) {
            record.value(target->session_uid);
            if (!target->session_uid)
              record.value(target);
            s.protected_links.append_as(id, target);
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

#include "graph_patch_seal.inc"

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
    /* A probe can omit flat inputs but cannot permute the surviving
     * prerequisites. Sort only to diagnose a failed ordered embedding. */
    int64_t matched = 0;
    for (const Edge &edge : observed)
      if (matched < expected.size() && edge == expected[matched])
        ++matched;
    if (matched != expected.size()) {
      s.blame(op->owner->owner->id_orig);
      s.mismatch = "input_order";
      std::sort(expected.begin(), expected.end());
      std::sort(observed.begin(), observed.end());
      for (const auto &[source, flags, name] : expected) {
        const auto range = std::equal_range(observed.begin(), observed.end(), Edge{source, flags, name});
        const auto want = std::equal_range(expected.begin(), expected.end(), Edge{source, flags, name});
        if (range.second - range.first < want.second - want.first) {
          s.mismatch = "missing_edge";
          for (Relation *edge : actual->inlinks)
            if (uintptr_t(edge->from) == source && name == edge->name)
              s.mismatch = edge->flag == flags ? "multiplicity" : "relation_flags";
          break;
        }
      }
      return "opaque_relation";
    }
  }
  return nullptr;
}

const char *opaque_difference(Snapshot &old, Snapshot &now, Plan &plan)
{
  for (const Row *row : plan.removed)
    if ((row->shape.unit || row->shape.retire) && !now.find(row->id))
      plan.departing.add(row->shape.uid);
  for (Row *row : plan.added)
    if (row->shape.unit && !old.find(row->id))
      plan.arriving.add(row->shape.uid);
  for (ID *id : old.animated_stacks)
    if (now.find(id) && !now.animated_stacks.contains(id))
      return "modifier_animation_change";
  for (ID *id : now.animated_stacks) {
    /* The builder sets MUTE from original DNA. A retained operation may
     * have been muted since then by the evaluated animation. */
    const Row *row = now.find(id);
    if (row && plan.arriving.contains(row->shape.uid))
      continue;
    if (!old.animated_stacks.contains(id))
      return "modifier_animation_change";
    IDNode *fresh = now.probe->find_id_node(id);
    ComponentNode *actual = row && row->node ? row->node->find_component(NodeType::GEOMETRY) :
                                              nullptr;
    ComponentNode *built = fresh ? fresh->find_component(NodeType::GEOMETRY) : nullptr;
    if (!actual || !built) {
      now.blame(id);
      return "modifier_binding";
    }
    for (const ModifierData &md : id_cast<Object *>(id)->modifiers) {
      if (!same_mute(actual->find_operation(OperationCode::MODIFIER, md.name),
                     built->find_operation(OperationCode::MODIFIER, md.name), DEPSOP_FLAG_MUTE))
      {
        now.blame(id);
        return "modifier_mute";
      }
    }
  }
  for (ID *id : old.records.keys()) {
    if (!now.records.contains(id) && !plan.departing.contains(old.find(id)->shape.uid))
      return "opaque_owner";
  }
  auto reorder_time = [&](const OperationRecord &) {
    plan.reorder_time = true;
    return true;
  };
  if (!old.certificate.time.compare(now.certificate.time, plan.departing, plan.arriving, reorder_time))
    return "time_order";
  auto reorder = [&](const OperationRecord &record) {
    const auto index = &record - now.certificate.operations.data();
    OperationNode *op = now.probe->operations[index];
    if (op->opcode == OperationCode::VIEW_LAYER_EVAL)
      plan.order_bases = true;
    else
      plan.reorder.append(op);
    return true;
  };
  for (auto item : now.records.items()) {
    if (now.expired())
      return "budget";
    if (plan.arriving.contains(now.find(item.key)->shape.uid))
      continue;
    const OwnerRecord *before = old.records.lookup_ptr(item.key);
    if (!before || !before->compare(item.value, plan.departing, plan.arriving, reorder)) {
      now.blame(item.key);
      now.mismatch = !before ? "new_boundary" :
                     before->metadata != item.value.metadata ? "owner_inputs" :
                     before->operations.size() != item.value.operations.size() ? "operations" :
                                                                                "operation_or_edge";
      return "opaque_builder";
    }
  }
  for (auto [owner, id] : now.protected_links) {
    if (old.find(owner) && bool(old.find(id)) != bool(now.find(id))) {
      now.blame(owner);
      return "opaque_link";
    }
  }
  return nullptr;
}

const char *attach(Depsgraph &graph, Snapshot &s)
{
  if (s.probe->has_animated_visibility && !graph.has_animated_visibility)
    return "visibility_state";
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
