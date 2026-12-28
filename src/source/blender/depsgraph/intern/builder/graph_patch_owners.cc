/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch.hh"
#include "graph_patch_stack.hh"

#include <algorithm>

#include "DNA_action_types.h"
#include "DNA_anim_types.h"
#include "DNA_mesh_types.h"
#include "DNA_key_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "intern/depsgraph_relation.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"
#include "intern/node/deg_node_time.hh"

namespace blender::deg::patch {
namespace {

/* build_object_data calls build_materials even for a previously built mesh. Remove one
 * occurrence per non-null slot when a user departs but its mesh stays. */
using EdgeCursors = Map<std::pair<ID *, ID *>, size_t>;
bool collect_edges(const Snapshot &old, const Row &mesh, Plan &plan, EdgeCursors &cursors)
{
  if (!mesh.shape.count) {
    return true;
  }
  ComponentNode *component = mesh.node->find_component(NodeType::SHADING);
  OperationNode *op = component ? component->find_operation(OperationCode::SHADING) : nullptr;
  if (!op) {
    return false;
  }
  return collect_slots(
      mesh.shape,
      old.slots,
      op->inlinks,
      [&](ID *material) -> size_t & { return cursors.lookup_or_add({mesh.id, material}, 0); },
      plan.extra_edges,
      [](Relation *edge, const ID *material) {
        return edge->from->type == NodeType::OPERATION && !edge->flag &&
               STREQ(edge->name, "Material -> Owner Shading") &&
               static_cast<OperationNode *>(edge->from)->owner->owner->id_orig == material;
      });
}

/* Discover the cut on the old graph while every operation is still alive. A null
 * candidate node means already queued. Collection geometry has an explicit edge
 * ledger and is checked separately after the work list reaches a fixed point. */
const char *close_owners(Snapshot &old, Snapshot &now, Plan &plan)
{
  if (plan.empty())
    return nullptr;
  /* Shapekeys -> mesh is emitted once per object user. Rebuild the
   * keyed data and its users together, including nested copy ordering. */
  auto queue_mesh = [&](const Row *user) {
    if (user->shape.kind != Kind::Object || !user->shape.data)
      return true;
    Row *mesh = now.find(static_cast<const ID *>(user->shape.data));
    if (!mesh || !mesh->node || mesh->shape.kind != Kind::Mesh || !mesh->shape.data)
      return true;
    if (!mesh->shape.variable())
      return false;
    mesh->node = nullptr;
    plan.removed.append(old.find(mesh->id));
    plan.added.append(mesh);
    return true;
  };
  const int added = plan.added.size();
  for (int i = 0; i < added; ++i)
    if (!queue_mesh(plan.added[i]))
      return "key_owner";
  int64_t work = 0;
  auto visit = [&](const Row *source, auto enqueue) -> const char * {
    if (!queue_mesh(source))
      return "key_owner";
    if (source->shape.kind == Kind::Mesh && source->shape.data &&
        !enqueue(static_cast<const ID *>(source->shape.data)))
      return "key_owner";
    for (ComponentNode *component : source->node->components.values()) {
      work += component->operations.size();
      if (!plan.added.is_empty() && work > old.operations / 2)
        return "batch_cost";
      for (OperationNode *op : component->operations) {
        for (Relation *edge : op->outlinks) {
          if (edge->flag & RELATION_FLAG_CYCLIC)
            return "cyclic_owner";
          if (edge->to->type != NodeType::OPERATION)
            return "live_consumer";
          IDNode *target = static_cast<OperationNode *>(edge->to)->owner->owner;
          if (target == source->node)
            continue;
          if (target->id_type == ID_GR && STREQ(edge->name, "Collection Geometry"))
            continue;
          /* A disappearing shallow collection owns its hierarchy edges.
           * No object callback binds the container. Detach only ordinary
           * visible, non-cyclic incidences into visibility-neutral sinks. */
          if (source->shape.kind == Kind::Collection && !source->shape.expanded &&
              source->shape.visible && !now.find(source->id) &&
              op->opcode == OperationCode::HIERARCHY &&
              static_cast<OperationNode *>(edge->to)->opcode == OperationCode::HIERARCHY &&
              !(static_cast<OperationNode *>(edge->to)->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY) &&
              ((target->id_type == ID_OB && !edge->flag &&
                STREQ(edge->name, "Collection -> Object hierarchy")) ||
               (target->id_type == ID_GR && edge->flag == RELATION_CHECK_BEFORE_ADD &&
                STREQ(edge->name, "Collection hierarchy"))))
          {
            plan.departing_memberships.add(edge);
            continue;
          }
          if (!enqueue(target->id_orig))
            return "live_consumer";
        }
      }
    }
    return nullptr;
  };
  if (const char *error = follow_consumers(old, now, plan, visit))
    return error;
  for (Row *row : plan.added) {
    row->rebuilding = true;
    row->flags = nullptr;
    row->old_base = -1;
  }
  plan.culprit = nullptr;
  return nullptr;
}

/* A unit is installed before direct users are built. Resolve only
 * retained or explicitly arriving operations, never a replacement's
 * old node. prepare_units also checks the incoming identity and cut. */
IDNode *input_node(Snapshot &now, const Plan &plan, const Row &row)
{
  if (row.node || !plan.arriving.contains(row.shape.uid))
    return row.node;
  IDNode *node = now.probe->find_id_node(row.id);
  return node && node->id_orig_session_uid == row.shape.uid ? node : nullptr;
}

bool mesh_safe(Snapshot &now, const Plan &plan, const ID *id)
{
  const Row *row = now.find(id);
  if (!row || row->shape.variable())
    return true;
  if (id->id_type() != ID_ME)
    return false;
  const Mesh &mesh = *id_cast<const Mesh *>(id);
  IDNode *node = input_node(now, plan, *row);
  return !mesh.key && !animation(mesh.adt) && !mesh.texcomesh && !mesh.id.lib &&
         !mesh.id.override_library && node && node->is_visible_on_build;
}

}  // namespace

const char *preflight(Depsgraph &graph)
{
  if (graph.patch_visibility_cycle && graph.has_animated_visibility)
    return "visibility_cycle";
  if (!graph.scene_cow)
    return "scene_copy";
  if (!graph.sync_writeback_callbacks.is_empty())
    return "pending_writeback";
  if (graph.id_nodes.size() != graph.patch_snapshot->rows.size())
    return "stale_snapshot";
  if (graph.time_source->tagged_for_update)
    return "time_update";
  /* A shifted binding is valid only after depsgraph_ensure_view_layer copies this scene.
   * DEG_graph_tag_relations_update normally schedules both operations via BASE_FLAGS. */
  IDNode *scene = graph.find_id_node(&graph.scene->id);
  auto tagged = [&](NodeType type) {
    ComponentNode *component = scene ? scene->find_component(type) : nullptr;
    return component && graph.entry_tags.contains(component->get_entry_operation());
  };
  if (!tagged(NodeType::COPY_ON_EVAL) || !tagged(NodeType::LAYER_COLLECTIONS)) {
    return "scene_tags";
  }
  return nullptr;
}

const char *prepare(Depsgraph &graph, Snapshot &now, Plan &plan)
{
  Snapshot &old = *graph.patch_snapshot;
  /* The first or last base can change the retained view-layer operation's
   * backward AFFECTS_VISIBILITY path through OBJECT_BASE_FLAGS. */
  IDNode *scene = graph.find_id_node(&graph.scene->id);
  ComponentNode *layers = scene ? scene->find_component(NodeType::LAYER_COLLECTIONS) : nullptr;
  OperationNode *view = layers ? layers->find_operation(OperationCode::VIEW_LAYER_EVAL) : nullptr;
  if (!view || old.bases.is_empty() != now.bases.is_empty() ||
      bool(view->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY) != !now.bases.is_empty())
  {
    now.blame(&graph.scene->id);
    return "visibility_root";
  }
  plan.order_bases = old.bases.as_span() != now.bases.as_span();
  if (const char *error = property_changes(old, now))
    return error;
  /* Scene undo reattaches by layer name. Callbacks capture index zero
   * and scene_cow, never the original ViewLayer. The Scene row still has
   * to match by address, session UID, inputs and residual operations. */
  const bool relocated = graph.time_source->layer.reader && old.layer_name == now.layer_name &&
                         scene && scene->id_cow == &graph.scene_cow->id &&
                         scene->id_orig_session_uid == graph.scene->id.session_uid;
  if (const char *error = difference(old, now, plan, relocated))
    return error;
  if (stack_changes(old, now, plan))
    return "local_stack";
  if (const char *error = opaque_difference(old, now, plan)) {
    return error;
  }
  if (const char *error = close_owners(old, now, plan))
    return error;
  plan.order_bases |= !plan.added.is_empty() || !plan.removed.is_empty();
  if (!resolve_drivers(now))
    return "driver_operation";
  if (const char *error = plan_collections(old, now, plan))
    return error;
  /* On a visibility cycle even otherwise independent output permutations
   * can affect first visits. Only an unchanged adjacency is admissible. */
  if (graph.patch_visibility_cycle && !plan.empty())
    return "visibility_cycle";
  auto parent_safe = [&](const ID *id) {
    const Row *parent = now.find(id);
    if (!parent)
      return true;
    const Object &ob = *id_cast<const Object *>(id);
    if (!ELEM(ob.type, OB_MESH, OB_EMPTY, OB_ARMATURE, OB_CAMERA, OB_LAMP) ||
        (ob.transflag & (OB_DUPLIVERTS | OB_DUPLIFACES | OB_DUPLIPARTS)))
      return false;
    IDNode *node = input_node(now, plan, *parent);
    if (!node)
      return parent->shape.kind == Kind::Object;
    ComponentNode *transform = node->find_component(NodeType::TRANSFORM);
    return node->is_visible_on_build && transform && transform->get_exit_operation();
  };
  EdgeCursors cursors;
  for (const Row *row : plan.removed) {
    if (now.expired())
      return "budget";
    plan.culprit = row;
    if (const auto *instance = old.instances.lookup_ptr(row->id)) {
      for (ID *id : instance->as_span().drop_front(1)) {
        const Row *source = now.find(id);
        if (source && source->node && !source->node->is_visible_on_build)
          return "instance_visibility";
      }
    }
    if (const StackInputs *stack = old.inputs.lookup_ptr(row->id)) {
      for (const Object *target : stack->targets) {
        /* The old target may already have been freed. */
        const Row *source = now.find(reinterpret_cast<const ID *>(target));
        if (source && source->node && !source->node->is_visible_on_build)
          return "stack_visibility";
      }
    }
    if (row->shape.parent && !parent_safe(static_cast<const ID *>(row->shape.parent))) {
      return "opaque_parent";
    }
    if (row->shape.kind == Kind::Object && row->shape.data) {
      const ID *data = static_cast<const ID *>(row->shape.data);
      if (!mesh_safe(now, plan, data))
        return "opaque_mesh";
      if (now.find(data) && now.find(data)->node &&
          !collect_edges(old, *old.find(data), plan, cursors))
      {
        return "material_edge";
      }
    }
    for (ComponentNode *component : row->node->components.values()) {
      for (OperationNode *op : component->operations) {
        for (Relation *edge : op->outlinks) {
          if (plan.departing_geometry.contains(edge) || plan.departing_memberships.contains(edge))
            continue;
          Row *consumer = now.find(static_cast<OperationNode *>(edge->to)->owner->owner->id_orig);
          if (consumer && consumer->node)
            return "live_consumer";
        }
      }
    }
  }
  /* Only the direct boundary must be marked built. The builder stops at these IDs. */
  auto input = [&](ID *id) {
    if (!id)
      return true;
    const Row *row = now.find(id);
    if (!row)
      return false;
    if (row->node)
      plan.retained_inputs.append(id);
    return true;
  };
  auto slots = [&](const Shape &shape) {
    for (int i = 0; i < shape.count; ++i) {
      if (!input(now.slots[shape.first + i]))
        return false;
    }
    return true;
  };
  auto dependencies = [&](Row &owner, auto visit) {
    if (owner.shape.parent) {
      Row *parent = now.find(static_cast<const ID *>(owner.shape.parent));
      if (!parent || !visit(*parent))
        return false;
    }
    if (const auto *instance = now.instances.lookup_ptr(owner.id)) {
      for (ID *id : instance->as_span().drop_front(1)) {
        Row *source = now.find(id);
        if (!source || (source->node && !source->node->is_visible_on_build) || !visit(*source))
          return false;
      }
    }
    if (const StackInputs *stack = now.inputs.lookup_ptr(owner.id)) {
      if (!input(stack->group))
        return false;
      if (stack->stock_group) {
        const Row *group = now.find(stack->group);
        if (!group || group->shape.kind != Kind::Opaque)
          return false;
        /* An arriving group participates in the same local visibility pass
         * as its users. A retained group already needs a visible seed. */
        if (!plan.arriving.contains(group->shape.uid) &&
            (!group->node || !group->node->is_visible_on_build))
          return false;
      }
      for (Object *target : stack->targets) {
        Row *source = now.find(&target->id);
        if (!source || (source->node && !source->node->is_visible_on_build) ||
            target->instance_collection || (target->transflag & OB_DUPLI) || !visit(*source) ||
            !input(&target->id))
          return false;
      }
    }
    return true;
  };
  for (Row *row : plan.added) {
    if (now.expired())
      return "budget";
    plan.culprit = row;
    if (row->shape.kind == Kind::Key) {
      Row *mesh = now.find(static_cast<const ID *>(row->shape.data));
      if (!mesh || mesh->node || !mesh->shape.mesh_user)
        return "key_owner";
      const auto *adt = id_cast<Key *>(row->id)->adt;
      if (adt && adt->action && !input(&adt->action->id))
        return "key_action";
    }
    if (row->shape.kind == Kind::Shader && !slots(row->shape))
      return "shader_input";
    if (row->shape.kind == Kind::Material && row->shape.data) {
      Row *tree = now.find(static_cast<const ID *>(row->shape.data));
      if (!tree || tree->node)
        return "embedded_owner";
    }
    if (row->shape.kind != Kind::Object) {
      continue;
    }
    Object *ob = id_cast<Object *>(row->id);
    if (!check_inputs(*row, dependencies))
      return "stack_boundary";
    if (ob->adt && ob->adt->action && !input(&ob->adt->action->id))
      return "action_input";
    if (ob->data && !mesh_safe(now, plan, ob->data))
      return "opaque_mesh";
    if (ob->data) {
      const Row *mesh = now.find(ob->data);
      IDNode *node = mesh && mesh->shape.count ? input_node(now, plan, *mesh) : nullptr;
      if (node) {
        /* A transferred mesh already has its copy dependency too. */
        ComponentNode *shading = node->find_component(NodeType::SHADING);
        OperationNode *op = shading ? shading->find_operation(OperationCode::SHADING) : nullptr;
        if (!op)
          return "material_edge";
        plan.retained_shading.add(op);
      }
    }
    if (ob->parent) {
      if (!parent_safe(&ob->parent->id))
        return "opaque_parent";
      input(&ob->parent->id);
    }
    if (!input(ob->data) || !slots(row->shape) || (ob->data && !slots(now.find(ob->data)->shape)))
      return "material_input";
  }
  plan.culprit = nullptr;
  if (const char *error = plan_owners(old, now, plan))
    return error;
  if (graph.patch_visibility_cycle && !plan.owners.is_empty())
    return "visibility_cycle";
  return prepare_units(graph, now, plan);
}

}  // namespace blender::deg::patch
