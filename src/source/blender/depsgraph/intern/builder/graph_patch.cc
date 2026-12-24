/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch.hh"
#include "graph_patch_callback.hh"
#include "graph_patch_passes.hh"

#include <algorithm>
#include <utility>

#include "BKE_lib_query.hh"
#include "BKE_object.hh"
#include "DNA_collection_types.h"
#include "DNA_layer_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "deg_builder_cache.h"
#include "deg_builder_nodes.h"
#include "deg_builder_relations.h"
#include "deg_builder_remove_noop.h"
#include "intern/depsgraph_relation.hh"
#include "intern/eval/deg_eval_copy_on_write.h"
#include "intern/eval/deg_eval_visibility.h"
#include "intern/node/deg_node_time.hh"

namespace blender::deg::patch {

void ReboundBase::operator()(blender::Depsgraph *graph) const
{
  BKE_object_eval_eval_base_flags(graph, scene, layer, object, index, from_set);
}

namespace {
/* Property roots are either retained or explicitly dispatched in add_nodes(). Stock property
 * dispatch would recursively rebuild whole collections. */
class AppendRelations : public DepsgraphRelationBuilder {
 public:
  using DepsgraphRelationBuilder::DepsgraphRelationBuilder;
  /* The membership ledger owns collection traversal. Stock instancing still
   * emits both ordered visible-member fan-ins on the instancer itself. */
  void build_collection(LayerCollection *, Collection *) override {}
  void build_idproperties(IDProperty *) override {}
};
class AppendNodes : public DepsgraphNodeBuilder {
 public:
  void build_idproperties(IDProperty *) override {}
  void build_object_instance_collection(Object *, bool) override {}
  /* Retained copies stay in this order through validation and finalization.
   * None of these builder steps evaluates or replaces a retained copy. */
  Vector<uint8_t> expanded;
  int64_t walks = 0;
  /* Match mesh_foreach_id and object_foreach_id on the evaluated copy, never
   * infer its links from original DNA. All other layouts use the stock walk. */
  void validate_copies()
  {
    auto check = [&](ID *owner, ID *target) {
      return target && ID_TYPE_USE_COPY_ON_EVAL(target->id_type()) &&
             foreach_id_cow_detect_need_for_update_callback(owner, target) == IDWALK_RET_STOP_ITER;
    };
    for (int i : graph_->id_nodes.index_range()) {
      if (i < expanded.size() && (expanded[i] & PATCH_LINKS_CLEAN))
        continue;
      IDNode *node = graph_->id_nodes[i];
      ID *id = node->id_cow;
      if (!id || id == node->id_orig ||
          !(i < expanded.size() ? bool(expanded[i] & PATCH_EXPANDED) :
                                  deg_eval_copy_is_expanded(id)) ||
          (id->recalc & ID_RECALC_SYNC_TO_EVAL) || (id->flag & ID_FLAG_EMBEDDED_DATA))
        continue;
      ++walks;
      auto slots = [&](const auto &owner) {
        for (int i = 0; i < owner.totcol; ++i)
          if (owner.mat[i] && check(id, &owner.mat[i]->id))
            break;
      };
      if (!id->override_library && ELEM(node->id_type, ID_ME, ID_OB) &&
          !has_links(id->properties) && !has_links(id->system_properties))
      {
        if (node->id_type == ID_ME) {
          const Mesh &mesh = *id_cast<Mesh *>(id);
          if (!mesh.adt && !mesh.key && !mesh.texcomesh) {
            slots(mesh);
            continue;
          }
        }
        else {
          const Object &ob = *id_cast<Object *>(id);
          if (!ob.adt && !ob.track && !ob.instance_collection && !ob.pd && !ob.pose &&
              !ob.rigidbody_constraint && ob.modifiers.is_empty() &&
              ob.greasepencil_modifiers.is_empty() && ob.constraints.is_empty() &&
              ob.shader_fx.is_empty() && ob.particlesystem.is_empty() && !ob.soft &&
              !ob.light_linking)
          {
            if (!check(id, ob.data) && !(ob.parent && check(id, &ob.parent->id)))
              slots(ob);
            continue;
          }
        }
      }
      BKE_library_foreach_ID_link(
          nullptr,
          id,
          [&](LibraryIDLinkCallbackData *item) {
            return check(item->self_id, *item->id_pointer) ? IDWALK_RET_STOP_ITER : IDWALK_RET_NOP;
          },
          nullptr,
          IDWALK_IGNORE_EMBEDDED_ID | IDWALK_READONLY);
    }
  }

  void end_build() override
  {
    /* The emitter set and expanded receiver/blocker lists are sealed. Do not
     * finalize an already finalized light-linking cache a second time. */
    tag_previously_tagged_nodes();
    validate_copies();
  }

  AppendNodes(Depsgraph &g, DepsgraphBuilderCache &cache, const Plan &plan, Snapshot &now)
      : DepsgraphNodeBuilder(g.bmain, &g, &cache)
  {
    scene_ = g.scene;
    view_layer_ = g.view_layer;
    view_layer_index_ = 0;
    /* Transfer only paired copies. Discarded storage must remain accessible
     * until the last evaluated user has been checked for stale pointers. */
    for (const Row *prior : plan.removed) {
      if (!now.find(prior->id))
        continue;
      IDNode *node = prior->node;
      IDInfo info{};
      if (node->id_cow != node->id_orig && deg_eval_copy_is_expanded(node->id_cow))
        info.id_cow = std::exchange(node->id_cow, nullptr);
      info.previously_visible_components_mask = node->visible_components_mask;
      info.previous_eval_flags = node->eval_flags;
      info.previous_customdata_masks = node->customdata_masks;
      id_info_hash_.add_new(node->id_orig_session_uid, info);
      for (ComponentNode *component : node->components.values()) {
        for (OperationNode *op : component->operations) {
          if (g.entry_tags.contains(op))
            saved_entry_tags_.append_as(op);
          if (op->flag & DEPSOP_FLAG_NEEDS_UPDATE)
            needs_update_operations_.append_as(op);
        }
      }
    }
    for (ID *id : plan.retained_inputs) {
      built_map_.tag_built(id);
    }
  }
};

void remove_nodes(Depsgraph &g, const Plan &plan)
{
  Set<Relation *> retired;
  Set<Node *> sources, targets;
  auto retire = [&](Relation *edge) {
    if (retired.add(edge)) {
      g.recycled_relations.append(edge);
      sources.add(edge->from);
      targets.add(edge->to);
    }
  };
  for (Relation *edge : plan.extra_edges)
    retire(edge);
  Set<OperationNode *> removed;
  for (const Row *row : plan.removed) {
    g.id_hash.remove(row->id);
    for (ComponentNode *component : row->node->components.values()) {
      forget_component(g, component);
      for (OperationNode *op : component->operations) {
        detach(op, removed, g.entry_tags, retire);
      }
    }
  }
  /* Undo the stock swaps before either endpoint changes adjacency.
   * Departing components have already released their private links. */
  for (OperationNode *op : removed)
    op->flag |= DEPSOP_FLAG_RETIRED;
  for (Node *source : sources)
    touch_component(g, source);
  for (Node *target : targets)
    touch_component(g, target);
  auto detached = [&](Relation *edge) { return retired.contains(edge); };
  for (Node *source : sources)
    source->outlinks.remove_if(detached);
  for (Node *target : targets)
    target->inlinks.remove_if(detached);
  /* Preserve pending flags and replay entry tags after compaction. */
  reset_operations(g, !removed.is_empty());
  auto previous_tags = std::move(g.entry_tags);
  for (OperationNode *op : previous_tags) {
    op->tag_update(&g, DEG_UPDATE_SOURCE_USER_EDIT);
  }
  g.id_nodes.clear();
}

uint8_t restore_node(Depsgraph &g, Row &row)
{
  IDNode &node = *row.node;
  if (node.name != row.id->name) {
    node.name = row.id->name;
  }
  /* build_empty_object also drops old geometry left by an earlier modifier stack. */
  const bool expanded = row.copy == CopyState::Inspect ? deg_eval_copy_is_expanded(node.id_cow) :
                                                         row.copy != CopyState::Unexpanded;
  if (!expanded)
    node.id_cow->recalc = 0;
  /* Only empties can lack data in the direct object grammar. */
  if (expanded && node.id_type == ID_OB && (row.shape.kind != Kind::Object || !row.shape.data) &&
      id_cast<Object *>(row.id)->type == OB_EMPTY &&
      id_cast<Object *>(row.id)->modifiers.is_empty())
  {
    BKE_object_free_derived_caches(reinterpret_cast<Object *>(node.id_cow));
  }
  if (row.base != row.old_base) {
    row.flags->evaluate = ReboundBase{
        0, g.scene_cow, reinterpret_cast<Object *>(node.id_cow), row.base, false};
    row.old_base = row.base;
  }
  row.retained_index = g.id_nodes.size();
  g.id_nodes.append(&node);
  uint8_t state = expanded ? PATCH_EXPANDED : 0;
  if (row.copy == CopyState::Clean)
    state |= PATCH_LINKS_CLEAN;
  /* Relations tags change evaluated recalc only. Read original recalc
   * here while comparing names, before any new tags are emitted. */
  if (!expanded || ELEM(node.id_type, ID_GR, ID_SCE) || row.id->recalc)
    state |= PATCH_FINALIZE;
  return state;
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

void add_nodes(Depsgraph &g,
               Snapshot &now,
               const Plan &plan,
               AppendNodes &nodes,
               DepsgraphBuilderCache &cache)
{
  LayerCollection shallow{};
  for (Row *row : plan.added) {
    if (row->shape.kind == Kind::Collection) {
      /* Non-null layer selects the shallow stock path. Membership has its own ledger. */
      shallow.collection = id_cast<Collection *>(row->id);
      nodes.build_collection(&shallow, shallow.collection);
      IDNode *node = g.find_id_node(row->id);
      node->is_visible_on_build = row->shape.visible;
      node->is_collection_fully_expanded = row->shape.expanded;
    }
    if (!ELEM(row->shape.kind, Kind::Object, Kind::Collection, Kind::Key))
      nodes.build_id(row->id);
    if (row->shape.kind == Kind::Object) {
      nodes.build_object(row->base,
                         id_cast<Object *>(row->id),
                         row->base >= 0 ? DEG_ID_LINKED_DIRECTLY : DEG_ID_LINKED_INDIRECTLY,
                         row->shape.visible);
    }
  }
  /* A parent can be encountered recursively before its own base. The flat
   * walk records promotions in full order, including earlier indirect visits. */
  for (Row *row : plan.added) {
    row->node = g.find_id_node(row->id);
    if (row->shape.kind == Kind::Object)
      row->node->is_visible_on_build = row->shape.visible;
  }
  /* Preserve Blender's invalid COW link detection, including the retained IDs. */
  const double begin = BLI_time_now_seconds();
  nodes.end_build();
  now.cow_ms = (BLI_time_now_seconds() - begin) * 1000;
  /* Match begin_build ownership. The original may already be gone, even in debug builds. */
  for (const Row *row : plan.removed) {
    ID *cow = std::exchange(row->node->id_cow, nullptr);
    delete row->node;
    if (cow && cow != row->id) {
      deg_free_eval_copy_datablock(cow);
      MEM_delete(cow);
    }
  }
  AppendRelations relations(g.bmain, &g, &cache);
  relations.resume_view_layer(g.scene, plan.retained_inputs);
  for (Row *row : plan.added) {
    if (row->base >= 0) {
      relations.build_object_from_view_layer_base(id_cast<Object *>(row->id));
      row->old_base = row->base;
      row->flags = row->node->find_component(NodeType::OBJECT_FROM_LAYER)
                       ->find_operation(OperationCode::OBJECT_BASE_FLAGS);
    }
    else if (row->shape.kind == Kind::Object)
      relations.build_object(id_cast<Object *>(row->id));
    else if (row->shape.kind == Kind::Collection)
      relations.build_parameters(row->id);
    else if (row->shape.kind != Kind::Key)
      relations.build_id(row->id);
  }
  for (OperationNode *op : plan.retained_shading) {
    restore_slot_order(
        op->inlinks,
        [](Relation *edge) { return STREQ(edge->name, "Material -> Owner Shading"); },
        [](Relation *edge) { return STREQ(edge->name, "Copy-on-Eval Dependency"); });
  }
  add_memberships(g, plan);
  for (Row *row : plan.added) {
    relations.build_copy_on_write_relations(row->node);
  }
  for (Row *row : plan.added)
    if (row->shape.kind == Kind::Object && id_cast<Object *>(row->id)->adt)
      relations.build_driver_relations(row->node);
}

}  // namespace

void apply(Depsgraph &g, Snapshot &now, const Plan &plan)
{
  const double start = BLI_time_now_seconds();
  exchange_physics(g, *now.probe);
  now.visibility = std::move(g.patch_snapshot->visibility);
  if (!plan.removed.is_empty())
    now.visibility.remove_if([&](const auto &item) {
      Row *r = now.find(item.component->owner->id_orig);
      return !r || !r->node;
    });
  for (auto [component, actual, possible] : now.visibility) {
    component->affects_visible_id = actual;
    component->possibly_affects_visible_id = possible;
  }
  DepsgraphBuilderCache cache;
  AppendNodes nodes(g, cache, plan, now);
  Set<ComponentNode *> touched;
  g.patch_touched = plan.empty() ? nullptr : &touched;
  remove_nodes(g, plan);
  const double restore = BLI_time_now_seconds();
  now.retire_ms = (restore - start) * 1000;
  restore_metadata(now);
  nodes.expanded.reserve(now.rows.size());
  for (int i : now.rows.index_range()) {
    Row &row = now.rows[i];
    if (i + 16 < now.rows.size()) {
      const Row &next = now.rows[i + 16];
      warm(next.id->name);
      warm(&next.id->recalc);
      warm(next.node);
      warm(&next.id->session_uid);
    }
    if (row.node) {
      nodes.expanded.append(restore_node(g, row));
    }
  }
  rebind_drivers(now);
  /* Recompute special flags as an OR over all current owners. A departed
   * last requester must clear its bit without erasing any probe demand. */
  auto update_flags = [&](ID *id) {
    Row *target = now.find(id);
    if (target && target->node) {
      IDNode *residual = now.probe->find_id_node(id);
      target->node->eval_flags = (residual ? residual->eval_flags : 0) |
                                 now.demands.lookup_default(id, 0);
      if (target->node->eval_flags != target->node->previous_eval_flags)
        nodes.expanded[target->retained_index] |= PATCH_FINALIZE;
    }
  };
  for (ID *id : g.patch_snapshot->demands.keys())
    update_flags(id);
  for (ID *id : now.demands.keys())
    update_flags(id);
  now.restore_ms = (BLI_time_now_seconds() - restore) * 1000;
  const int retained = g.id_nodes.size();
  if (plan.empty()) {
    /* Even with no edge edits restore_node reset enabled bits. */
    auto &work = g.time_source->work;
    work.visibility_stable = false;
    /* Restored components may now expose pending parents. A reseed already
     * collects them from the operation flags on the next flush. */
    if (!work.reseed) {
      work.wake();
    }
    const double begin = BLI_time_now_seconds();
    nodes.validate_copies();
    now.cow_ms = (BLI_time_now_seconds() - begin) * 1000;
    g.need_update_nodes_visibility = false;
  }
  else {
    const double build_start = BLI_time_now_seconds();
    auto previous_ops = std::move(g.operations);
    add_nodes(g, now, plan, nodes, cache);
    auto all_ids = std::move(g.id_nodes);
    g.id_nodes.extend(all_ids.as_span().drop_front(retained));
    finish_append(g, plan);
    for (IDNode *node : g.id_nodes) {
      if (!node->is_visible_on_build) {
        for (ComponentNode *component : node->components.values())
          now.visibility.append(
              {component, component->affects_visible_id, component->possibly_affects_visible_id});
      }
    }
    g.id_nodes = std::move(all_ids);
    previous_ops.extend(g.operations);
    g.operations = std::move(previous_ops);
    now.build_ms = (BLI_time_now_seconds() - build_start) * 1000 - now.cow_ms;
  }
  g.patch_touched = nullptr;
  now.checked_copies = nodes.walks;
  const double finalize = BLI_time_now_seconds();
  /* A dark region without a promoted component has no path from a
   * visibility seed. Otherwise at least the first cross-ID predecessor
   * would have been promoted, independent of sibling order. Checking
   * promoted owners also includes every adjacent dark predecessor. */
  now.dynamic.armed = !g.patch_visibility_cycle;
  const bool certified = g.patch_snapshot->dynamic.certified;
  IDNode *last = nullptr;
  for (auto [component, actual, possible] : now.visibility) {
    if ((possible || actual) && component->type != NodeType::SYNCHRONIZATION &&
        component->owner != last)
    {
      last = component->owner;
      if (!certified || now.find(last->id_orig)->rebuilding)
        now.dynamic.changed.append(last);
    }
  }
  now.dynamic.certified = now.dynamic.armed && now.dynamic.changed.is_empty();
  finalize_patch_ids(g.bmain, &g, nodes.expanded);
  /* Restore first-encounter order for public graph iteration. */
  if (!plan.added.is_empty()) {
    g.id_nodes.clear();
    for (Row &row : now.rows)
      g.id_nodes.append(row.node);
  }
  DEG_graph_tag_on_visible_update(reinterpret_cast<blender::Depsgraph *>(&g), false);
  g.need_update_relations = false;
  now.finalize_ms = (BLI_time_now_seconds() - finalize) * 1000;
}

}  // namespace blender::deg::patch
