/* SPDX-FileCopyrightText: 2022 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#include "intern/eval/deg_eval_visibility.h"

#include "DNA_layer_types.h"
#include "DNA_modifier_types.h"
#include "DNA_object_types.h"

#include "BLI_assert.hh"
#include "BLI_listbase.hh"
#include "BLI_stack.hh"

#include "DEG_depsgraph.hh"

/* MIXAR sparse evaluation begin */
#include "intern/node/deg_node_time.hh"
/* MIXAR sparse evaluation end */
#include "intern/depsgraph.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/node/deg_node.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

/* MIXAR graph patch begin */
#include "intern/builder/graph_patch.hh"
#include "intern/node/deg_node_time.hh"
/* MIXAR graph patch end */

namespace blender::deg {

/* MIXAR graph patch begin */
static void visibility_changed(Depsgraph *graph, IDNode *owner, bool affects_seed)
{
  /* Workers touch only graph nodes. The coordinator consumes the list after the barrier. */
  std::lock_guard lock(graph->patch_visibility_mutex);
  if (affects_seed && graph->patch_snapshot && graph->patch_snapshot->dynamic.armed) {
    patch::DynamicVisibility &state = graph->patch_snapshot->dynamic;
    state.build_inputs = state.certified = false;
    state.changed.append(owner);
  }
  graph->time_source->work.visibility_changed.store(true, std::memory_order_relaxed);
}
/* MIXAR graph patch end */

void deg_evaluate_object_node_visibility(blender::Depsgraph *depsgraph, IDNode *id_node)
{
  BLI_assert(GS(id_node->id_cow->name) == ID_OB);

  Depsgraph *graph = reinterpret_cast<Depsgraph *>(depsgraph);
  const Object *object = reinterpret_cast<const Object *>(id_node->id_cow);

  DEG_debug_print_eval(depsgraph, __func__, object->id.name, &object->id);

  const int required_flags = (graph->mode == DAG_EVAL_VIEWPORT) ? BASE_ENABLED_VIEWPORT :
                                                                  BASE_ENABLED_RENDER;

  const bool is_enabled = !graph->use_visibility_optimization ||
                          object->base_flag & required_flags;

  if (id_node->is_enabled_on_eval != is_enabled) {
    id_node->is_enabled_on_eval = is_enabled;

    /* Tag dependency graph for changed visibility, so that it is updated on all dependencies prior
     * to a pass of an actual evaluation. */
    /* MIXAR graph patch begin */
    visibility_changed(graph, id_node, id_node->is_visible_on_build);
    /* MIXAR graph patch end */
  }
}

void deg_evaluate_object_modifiers_mode_node_visibility(blender::Depsgraph *depsgraph,
                                                        IDNode *id_node)
{
  BLI_assert(GS(id_node->id_cow->name) == ID_OB);

  Depsgraph *graph = reinterpret_cast<Depsgraph *>(depsgraph);
  const Object *object = reinterpret_cast<const Object *>(id_node->id_cow);

  DEG_debug_print_eval(depsgraph, __func__, object->id.name, &object->id);

  if (object->modifiers.is_empty()) {
    return;
  }

  const ModifierMode modifier_mode = (graph->mode == DAG_EVAL_VIEWPORT) ? eModifierMode_Realtime :
                                                                          eModifierMode_Render;

  const ComponentNode *geometry_component = id_node->find_component(NodeType::GEOMETRY);
  for (ModifierData &modifier : object->modifiers) {
    OperationNode *modifier_node = geometry_component->find_operation(OperationCode::MODIFIER,
                                                                      modifier.name);

    BLI_assert_msg(modifier_node != nullptr,
                   "Modifier node in depsgraph is not found. Likely due to missing "
                   "DEG_relations_tag_update().");

    const bool modifier_enabled = !graph->use_visibility_optimization ||
                                  (modifier.mode & modifier_mode);
    const int mute_flag = modifier_enabled ? 0 : DEPSOP_FLAG_MUTE;
    if ((modifier_node->flag & DEPSOP_FLAG_MUTE) != mute_flag) {
      modifier_node->flag &= ~DEPSOP_FLAG_MUTE;
      modifier_node->flag |= mute_flag;

      /* MIXAR graph patch begin */
      visibility_changed(graph, id_node, true);
      /* MIXAR graph patch end */
    }
  }
}

void deg_graph_flush_visibility_flags(Depsgraph *graph)
{
  /* MIXAR sparse evaluation begin */
  auto &work = graph->time_source->work;
  if (!graph->is_evaluating) {
    graph->time_source->layer.topology_changed();
    work.topology_changed();
    /* A new graph owns a new time source. A subsequent builder walk on this source
     * can be an append with boundary inlinks temporarily detached. */
    work.direct_dag &= work.check_appended == -1;
    work.check_appended = work.built ? graph->operations.size() : 0;
    work.built = true;
  }
  else if (!work.full) {
    work.wake();
  }
  bool advanced = false;
  /* MIXAR sparse evaluation end */
  enum {
    DEG_NODE_VISITED = (1 << 0),
  };

  for (IDNode *id_node : graph->id_nodes) {
    for (ComponentNode *comp_node : id_node->components.values()) {
      /* MIXAR sparse evaluation begin. Initialize new components, including patch additions.
       * The editor pass releases this scratch after gathering each changed component. */
      comp_node->custom_flags = 0;
      /* MIXAR sparse evaluation end */
      comp_node->possibly_affects_visible_id = id_node->is_visible_on_build;
      comp_node->affects_visible_id = id_node->is_visible_on_build && id_node->is_enabled_on_eval;

      /* Visibility component is always to be considered to have the same visibility as the
       * `id_node->is_visible_on_build`. This is because the visibility is to be evaluated
       * regardless of its current state as it might get changed due to animation. */
      if (comp_node->type == NodeType::VISIBILITY) {
        comp_node->affects_visible_id = id_node->is_visible_on_build;
      }

      /* Enforce "visibility" of the synchronization component.
       *
       * This component is never connected to other ID nodes, and hence can not be handled in the
       * same way as other components needed for evaluation. It is only needed for proper
       * evaluation of the ID node it belongs to.
       *
       * The design is such that the synchronization is supposed to happen whenever any part of the
       * ID changed/evaluated. Here we mark the component as "visible" so that genetic recalc flag
       * flushing and scheduling will handle the component in a generic manner. */
      if (comp_node->type == NodeType::SYNCHRONIZATION) {
        comp_node->possibly_affects_visible_id = true;
        comp_node->affects_visible_id = true;
      }
    }
  }

  Stack<OperationNode *> stack;
  /* MIXAR graph patch begin */
  graph->patch_visibility_cycle = false;
  /* MIXAR graph patch end */

  for (OperationNode *op_node : graph->operations) {
    op_node->custom_flags = 0;
    op_node->num_links_pending = 0;
    for (Relation *rel : op_node->outlinks) {
      if ((rel->to->type == NodeType::OPERATION) && (rel->flag & RELATION_FLAG_CYCLIC) == 0) {
        ++op_node->num_links_pending;
      }
      /* MIXAR graph patch begin */
      else if (rel->flag & RELATION_FLAG_CYCLIC) {
        graph->patch_visibility_cycle = true;
      }
      /* MIXAR graph patch end */
    }
    if (op_node->num_links_pending == 0) {
      stack.push(op_node);
      op_node->custom_flags |= DEG_NODE_VISITED;
    }
  }

  while (!stack.is_empty()) {
    OperationNode *op_node = stack.pop();

    /* Flush flags to parents. */
    for (Relation *rel : op_node->inlinks) {
      if (rel->from->type == NodeType::OPERATION) {
        const OperationNode *op_to = reinterpret_cast<const OperationNode *>(rel->to);
        const ComponentNode *comp_to = op_to->owner;

        /* Ignore the synchronization target.
         * It is always visible and should not affect on other components. */
        if (comp_to->type == NodeType::SYNCHRONIZATION) {
          continue;
        }

        OperationNode *op_from = reinterpret_cast<OperationNode *>(rel->from);
        ComponentNode *comp_from = op_from->owner;

        /* MIXAR sparse evaluation begin. A cyclic edge can propagate another bit on
         * the next pass, even if no base or modifier changes. */
        advanced |= (op_to->flag & ~op_from->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY) != 0;
        /* MIXAR sparse evaluation end */
        op_from->flag |= (op_to->flag & OperationFlag::DEPSOP_FLAG_AFFECTS_VISIBILITY);

        if (rel->flag & RELATION_NO_VISIBILITY_CHANGE) {
          continue;
        }

        const bool target_possibly_affects_visible_id = comp_to->possibly_affects_visible_id;

        bool target_affects_visible_id = comp_to->affects_visible_id;

        /* This is a bit arbitrary but the idea here is following:
         *
         *  - When another object is used by a disabled modifier we do not want that object to
         *    be considered needed for evaluation.
         *
         *  - However, we do not want to take mute flag during visibility propagation within the
         *    same object. Otherwise drivers and transform dependencies of the geometry component
         *    entry component might not be properly handled.
         *
         * This code works fine for muting modifiers, but might need tweaks when mute is used for
         * something else. */
        if (comp_from != comp_to && (op_to->flag & DEPSOP_FLAG_MUTE)) {
          target_affects_visible_id = false;
        }

        /* Visibility component forces all components of the current ID to be considered as
         * affecting directly visible. */
        if (comp_from->type == NodeType::VISIBILITY) {
          const IDNode *id_node_from = comp_from->owner;
          if (target_possibly_affects_visible_id) {
            for (ComponentNode *comp_node : id_node_from->components.values()) {
              comp_node->possibly_affects_visible_id |= target_possibly_affects_visible_id;
            }
          }
          if (target_affects_visible_id) {
            for (ComponentNode *comp_node : id_node_from->components.values()) {
              comp_node->affects_visible_id |= target_affects_visible_id;
            }
          }
        }
        else {
          comp_from->possibly_affects_visible_id |= target_possibly_affects_visible_id;
          comp_from->affects_visible_id |= target_affects_visible_id;
        }
      }
    }

    /* Schedule parent nodes. */
    for (Relation *rel : op_node->inlinks) {
      if (rel->from->type == NodeType::OPERATION) {
        OperationNode *op_from = static_cast<OperationNode *>(rel->from);
        if ((rel->flag & RELATION_FLAG_CYCLIC) == 0) {
          BLI_assert(op_from->num_links_pending > 0);
          --op_from->num_links_pending;
        }
        if ((op_from->num_links_pending == 0) && (op_from->custom_flags & DEG_NODE_VISITED) == 0) {
          stack.push(op_from);
          op_from->custom_flags |= DEG_NODE_VISITED;
        }
      }
    }
  }

  /* MIXAR sparse evaluation begin. Builder pruning and patching can change relations
   * after this walk. Cache only a fixed point on the completed graph. */
  work.direct_dag &= !graph->patch_visibility_cycle && !graph->is_evaluating;
  work.visibility_stable = graph->is_evaluating && !advanced;
  /* MIXAR sparse evaluation end */
  graph->need_update_nodes_visibility = false;
}

/* MIXAR graph patch begin */
void deg_graph_flush_visibility_flags_if_needed(Depsgraph *graph)
{
  auto &work = graph->time_source->work;
  const bool changed = work.visibility_changed.exchange(false);
  graph->need_update_nodes_visibility |= changed;
  if (!changed && !work.full && work.visibility_stable &&
      !(graph->patch_snapshot && graph->patch_snapshot->dynamic.armed))
  {
    if (work.verify && graph->need_update_nodes_visibility) {
      if (!patch::verify_visibility(*graph)) {
        work.full = work.reseed = work.clear_all = true;
      }
    }
    graph->need_update_nodes_visibility = false;
    return;
  }
  if (!graph->need_update_nodes_visibility) {
    return;
  }
  if (graph->patch_snapshot && graph->patch_snapshot->dynamic.armed) {
    if (work.full) {
      graph->patch_snapshot->dynamic.armed = false;
      deg_graph_flush_visibility_flags(graph);
      return;
    }
    if (!work.visibility_stable || !graph->patch_snapshot->dynamic.changed.is_empty()) {
      work.wake();
    }
    graph->patch_snapshot->dynamic.verify |= work.verify;
    if (patch::flush_dynamic_visibility(*graph)) {
      work.visibility_stable = graph->patch_snapshot != nullptr;
      work.direct_dag = false;
      if (!work.visibility_stable) {
        work.full = work.reseed = work.clear_all = true;
      }
      return;
    }
  }
  deg_graph_flush_visibility_flags(graph);
}
/* MIXAR graph patch end */

}  // namespace blender::deg
