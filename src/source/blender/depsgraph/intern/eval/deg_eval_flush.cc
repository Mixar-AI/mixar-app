/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Core routines for how the Depsgraph works.
 */

#include <cstdlib>
#include <cstring>

#include "intern/eval/deg_eval_flush.h"

#include <algorithm>
#include <deque>

#include "BLI_listbase.hh"
#include "BLI_task_c.hh"
#include "BLI_utildefines.hh"

#include "BKE_global.hh"
#include "BKE_key.hh"
#include "BKE_object.hh"
#include "BKE_scene.hh"

#include "DRW_engine.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_debug.hh"

#include "intern/debug/deg_debug.h"
#include "intern/depsgraph.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/depsgraph_update.hh"
#include "intern/node/deg_node.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_factory.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"
#include "intern/node/deg_node_time.hh"

#include "intern/eval/deg_eval_copy_on_write.h"

/* Invalidate data-block data when update is flushed on it.
 *
 * The idea of this is to help catching cases when area is accessing data which
 * is not yet evaluated, which could happen due to missing relations. The issue
 * is that usually that data will be kept from previous frame, and it looks to
 * be plausible.
 *
 * This ensures that data does not look plausible, making it much easier to
 * catch usage of invalid state. */
#undef INVALIDATE_ON_FLUSH

/* MIXAR sparse evaluation begin */
#include "sparse_edges.hh"
#include "sparse_binding.hh"
#include "DNA_scene_types.h"
#include "BKE_layer.hh"
#include "BKE_object_types.hh"
/* MIXAR sparse evaluation end */

namespace blender::deg {

enum {
  ID_STATE_NONE = 0,
  ID_STATE_MODIFIED = 1,
};

enum {
  COMPONENT_STATE_NONE = 0,
  COMPONENT_STATE_SCHEDULED = 1,
  COMPONENT_STATE_DONE = 2,
};

using FlushQueue = std::deque<OperationNode *>;

namespace {

/* MIXAR sparse evaluation begin */
#include "sparse_reader.inc"
#include "sparse_flush_verify.inc"
/* MIXAR sparse evaluation end */

void flush_init_id_node_func(void *__restrict data_v,
                             const int i,
                             const TaskParallelTLS *__restrict /*tls*/)
{
  Depsgraph *graph = static_cast<Depsgraph *>(data_v);
  IDNode *id_node = graph->id_nodes[i];
  id_node->custom_flags = ID_STATE_NONE;
  for (ComponentNode *comp_node : id_node->components.values()) {
    comp_node->custom_flags = COMPONENT_STATE_NONE;
  }
}

inline void flush_prepare(Depsgraph *graph)
{
  for (OperationNode *node : graph->operations) {
    node->scheduled = false;
  }

  {
    const int num_id_nodes = graph->id_nodes.size();
    TaskParallelSettings settings;
    BLI_parallel_range_settings_defaults(&settings);
    settings.min_iter_per_thread = 1024;
    BLI_task_parallel_range(0, num_id_nodes, graph, flush_init_id_node_func, &settings);
  }
}

inline void flush_schedule_entrypoints(Depsgraph *graph, FlushQueue *queue)
{
  for (OperationNode *op_node : graph->entry_tags) {
    queue->push_back(op_node);
    op_node->scheduled = true;
    DEG_DEBUG_PRINTF((::blender::Depsgraph *)graph,
                     EVAL,
                     "Operation is entry point for update: %s\n",
                     op_node->identifier().c_str());
  }
}

inline void flush_handle_id_node(IDNode *id_node)
{
  id_node->custom_flags = ID_STATE_MODIFIED;
}

/* TODO(sergey): We can reduce number of arguments here. */
/* MIXAR sparse evaluation begin */
inline void flush_handle_component_node(IDNode *id_node,
                                        ComponentNode *comp_node,
                                        FlushQueue *queue,
                                        TimeSourceNode *source)
/* MIXAR sparse evaluation end */
{
  /* We only handle component once. */
  if (comp_node->custom_flags == COMPONENT_STATE_DONE) {
    return;
  }
  comp_node->custom_flags = COMPONENT_STATE_DONE;
  /* Tag all required operations in component for update, unless this is a
   * special component where we don't want all operations to be tagged.
   *
   * TODO(sergey): Make this a more generic solution. */
  if (!ELEM(comp_node->type, NodeType::PARTICLE_SETTINGS, NodeType::PARTICLE_SYSTEM)) {
    const bool is_geometry_component = comp_node->type == NodeType::GEOMETRY;
    for (OperationNode *op : comp_node->operations) {
      /* Special case for the visibility operation in the geometry component.
       *
       * This operation is a part of the geometry component so that manual tag for geometry recalc
       * ensures that the visibility is re-evaluated. This operation is not to be re-evaluated when
       * an update is flushed to the geometry component via a time dependency or a driver targeting
       * a modifier. Skipping update in this case avoids CPU time unnecessarily spent looping over
       * modifiers and looking up operations by name in the visibility evaluation function. */
      if (is_geometry_component && op->opcode == OperationCode::VISIBILITY) {
        continue;
      }
      /* MIXAR sparse evaluation begin */
      op->flag |= DEPSOP_FLAG_NEEDS_UPDATE;
      if (!source->work.full) {
        source->work.add(op);
        if (op->opcode == OperationCode::LIGHT_LINKING_UPDATE &&
            comp_node->type == NodeType::SHADING)
        {
          reader_resume_shading(*source, op, queue);
        }
      }
      /* MIXAR sparse evaluation end */
    }
  }
  /* when some target changes bone, we might need to re-run the
   * whole IK solver, otherwise result might be unpredictable. */
  if (comp_node->type == NodeType::BONE) {
    ComponentNode *pose_comp = id_node->find_component(NodeType::EVAL_POSE);
    BLI_assert(pose_comp != nullptr);
    if (pose_comp->custom_flags == COMPONENT_STATE_NONE) {
      queue->push_front(pose_comp->get_entry_operation());
      pose_comp->custom_flags = COMPONENT_STATE_SCHEDULED;
    }
  }
}

/* Schedule children of the given operation node for traversal.
 *
 * One of the children will bypass the queue and will be returned as a function
 * return value, so it can start being handled right away, without building too
 * much of a queue.
 */
/* MIXAR sparse evaluation begin */
inline OperationNode *flush_schedule_children(OperationNode *op_node,
                                              FlushQueue *queue,
                                              TimeSourceNode *time)
/* MIXAR sparse evaluation end */
{
  if (op_node->flag & DEPSOP_FLAG_USER_MODIFIED) {
    ComponentNode *component_node = op_node->owner;
    component_node->is_user_modified = true;
    component_node->owner->is_user_modified = true;
  }

  OperationNode *result = nullptr;
  for (Relation *rel : sparse::outgoing(time, op_node)) /* MIXAR */ {
    /* Flush is forbidden, completely. */
    if (rel->flag & RELATION_FLAG_NO_FLUSH) {
      continue;
    }
    /* Relation only allows flushes on user changes, but the node was not
     * affected by user. */
    if ((rel->flag & RELATION_FLAG_FLUSH_USER_EDIT_ONLY) &&
        (op_node->flag & DEPSOP_FLAG_USER_MODIFIED) == 0)
    {
      continue;
    }
    OperationNode *to_node = static_cast<OperationNode *>(rel->to);
    if (reader_hierarchy_edge(*time, *op_node, *to_node)) {
      continue;
    }
    /* Always flush flushable flags, so children always know what happened
     * to their parents. */
    to_node->flag |= (op_node->flag & DEPSOP_FLAG_FLUSH);
    /* Flush update over the relation, if it was not flushed yet. */
    if (to_node->scheduled) {
      continue;
    }
    if (result != nullptr) {
      queue->push_front(to_node);
    }
    else {
      result = to_node;
    }
    to_node->scheduled = true;
  }
  return result;
}

/* NOTE: It will also accumulate flags from changed components. */
/* MIXAR sparse evaluation begin */
/* The registered ED_render_id_flush_update has no object handler. Its
 * sequencer hook ignores SELECT, but explicit BASE_FLAGS still invalidates
 * camera-input strips. Scene updates must always refresh texture paint. */
bool layer_editor_noop(const IDNode *node)
{
  return node->id_type == ID_OB &&
         ((node->id_orig->recalc | node->id_cow->recalc) & ~ID_RECALC_SELECT) == 0;
}

void flush_editors_id_update(Depsgraph *graph,
                             const DEGEditorUpdateContext *update_ctx,
                             Span<IDNode *> ids)
{
  for (IDNode *id_node : ids) {
    if (!id_node->mixar_modified) {
      continue;
    }
    id_node->mixar_modified = false;
    graph->time_source->work.touch(id_node);
    /* MIXAR sparse evaluation end */
    DEG_graph_id_type_tag(reinterpret_cast<::blender::Depsgraph *>(graph),
                          GS(id_node->id_orig->name));
    /* TODO(sergey): Do we need to pass original or evaluated ID here? */
    ID *id_orig = id_node->id_orig;
    ID *id_cow = id_node->id_cow;
    /* Gather recalc flags from all changed components. */
    for (ComponentNode *comp_node : id_node->components.values()) {
      if (comp_node->custom_flags != COMPONENT_STATE_DONE) {
        continue;
      }
      /* MIXAR sparse evaluation begin */
#ifndef INVALIDATE_ON_FLUSH
      comp_node->custom_flags = COMPONENT_STATE_NONE;
#endif
      /* MIXAR sparse evaluation end */
      DepsNodeFactory *factory = type_get_factory(comp_node->type);
      BLI_assert(factory != nullptr);
      id_cow->recalc |= factory->id_recalc_tag();
    }
    if (!(id_orig->tag & ID_TAG_RUNTIME) && (id_cow->recalc & ID_RECALC_ALL)) {
      graph->document_updated = true;
    }
    DEG_DEBUG_PRINTF((blender::Depsgraph *)graph,
                     EVAL,
                     "Accumulated recalc bits for %s: %u\n",
                     id_orig->name,
                     uint(id_cow->recalc));

    /* Inform editors. Only if the data-block is being evaluated a second
     * time, to distinguish between user edits and initial evaluation when
     * the data-block becomes visible.
     *
     * TODO: image data-blocks do not use copy-on-eval, so might not be detected
     * correctly. */
    if (deg_eval_copy_is_expanded(id_cow)) {
      if (graph->is_active && id_node->is_user_modified) {
        /* MIXAR sparse evaluation begin */
        if (!graph->time_source->work.full && graph->time_source->layer.filtered &&
            layer_editor_noop(id_node))
        {
          continue;
        }
        /* MIXAR sparse evaluation end */
        deg_editors_id_update(update_ctx, id_orig);
      }
    }
  }
}

#ifdef INVALIDATE_ON_FLUSH
void invalidate_tagged_evaluated_transform(ID *id)
{
  const ID_Type id_type = GS(id->name);
  switch (id_type) {
    case ID_OB: {
      Object *object = (Object *)id;
      std::fill_n((float *)object->object_to_world().ptr(), 16, NAN);
      break;
    }
    default:
      break;
  }
}

void invalidate_tagged_evaluated_geometry(ID *id)
{
  const ID_Type id_type = GS(id->name);
  switch (id_type) {
    case ID_OB: {
      Object *object = (Object *)id;
      BKE_object_free_derived_caches(object);
      break;
    }
    default:
      break;
  }
}
#endif

void invalidate_tagged_evaluated_data(Depsgraph *graph)
{
#ifdef INVALIDATE_ON_FLUSH
  for (IDNode *id_node : graph->id_nodes) {
    if (id_node->custom_flags != ID_STATE_MODIFIED) {
      continue;
    }
    ID *id_cow = id_node->id_cow;
    if (!deg_eval_copy_is_expanded(id_cow)) {
      continue;
    }
    for (ComponentNode *comp_node : id_node->components.values()) {
      if (comp_node->custom_flags != COMPONENT_STATE_DONE) {
        continue;
      }
      switch (comp_node->type) {
        case ID_RECALC_TRANSFORM:
          invalidate_tagged_evaluated_transform(id_cow);
          break;
        case ID_RECALC_GEOMETRY:
          invalidate_tagged_evaluated_geometry(id_cow);
          break;
        default:
          break;
      }
    }
  }
#else
  (void)graph;
#endif
}

}  // namespace

void deg_graph_flush_updates(Depsgraph *graph)
{
  /* Sanity checks. */
  BLI_assert(graph != nullptr);
  Main *bmain = graph->bmain;

  graph->time_source->flush_update_tag(graph);

  /* Nothing to update, early out. */
  if (graph->entry_tags.is_empty()) {
    return;
  }
  /* Reset all flags, get ready for the flush. */
  /* MIXAR sparse evaluation begin */
  auto &work = graph->time_source->work;
  work.full = work.force_flush || graph->is_evaluating || sparse::enabled("MIXAR_DEG_EVAL_FULL");
#ifdef INVALIDATE_ON_FLUSH
  work.full = true;
#endif
  static const bool verify_restore = [] {
    const char *mode = std::getenv("MIXAR_UNDO_GRAPH");
    return mode && std::strcmp(mode, "verify") == 0;
  }();
  work.verify = !work.full && (sparse::enabled("MIXAR_DEG_EVAL_VERIFY") ||
                              (verify_restore && graph->time_source->layer.transform_restore));
  Vector<IDNode *> modified;
  if (work.full) {
    flush_prepare(graph);
    work.reseed = true;
    work.clear_all = true;
  }
  else if (work.reseed) {
    work.seed(graph->operations, [](OperationNode *op) {
      return op->flag & DEPSOP_FLAG_NEEDS_UPDATE;
    });
  }
  if (work.verify) {
    stock_flush_plan(graph);
  }
  work.dense = false;
  const bool reader = graph->time_source->layer.reader;
  sparse::prepare_layer(graph);
  const int64_t entry_count = graph->entry_tags.size();
  /* MIXAR sparse evaluation end */
  /* Starting from the tagged "entry" nodes, flush outwards. */
  FlushQueue queue;
  flush_schedule_entrypoints(graph, &queue);
  /* Prepare update context for editors. */
  DEGEditorUpdateContext update_ctx;
  update_ctx.bmain = bmain;
  update_ctx.depsgraph = reinterpret_cast<::blender::Depsgraph *>(graph);
  update_ctx.scene = graph->scene;
  update_ctx.view_layer = graph->view_layer;
  /* Do actual flush. */
  while (!queue.empty()) {
    OperationNode *op_node = queue.front();
    queue.pop_front();
    while (op_node != nullptr) {
      /* Tag operation as required for update. */
      op_node->flag |= DEPSOP_FLAG_NEEDS_UPDATE;
      /* Inform corresponding ID and component nodes about the change. */
      ComponentNode *comp_node = op_node->owner;
      IDNode *id_node = comp_node->owner;
      /* MIXAR sparse evaluation begin */
      if (!work.full) {
        work.add(op_node);
      }
      if (!id_node->mixar_modified) {
        id_node->mixar_modified = true;
        if (!work.full) {
          modified.append(id_node);
        }
        flush_handle_id_node(id_node);
      }
      flush_handle_component_node(id_node, comp_node, &queue, graph->time_source);
      /* MIXAR sparse evaluation end */
      /* Flush to nodes along links. */
      op_node = flush_schedule_children(op_node, &queue, graph->time_source); /* MIXAR */
    }
  }
  /* Inform editors about all changes. */
  /* MIXAR sparse evaluation begin */
  if (work.verify && !verify_flush(graph)) {
    /* No editor has run yet. Re-flush with the stock edges and scratch state. */
    for (IDNode *id : modified) {
      id->mixar_modified = false;
    }
    work.force_flush = true;
    deg_graph_flush_updates(graph);
    work.force_flush = false;
    return;
  }
  if (work.full || modified.size() * 8 > graph->id_nodes.size()) {
    flush_editors_id_update(graph, &update_ctx, graph->id_nodes);
  }
  else {
    std::sort(modified.begin(), modified.end(), [](const IDNode *a, const IDNode *b) {
      return a->mixar_order < b->mixar_order;
    });
    flush_editors_id_update(graph, &update_ctx, modified);
  }
  /* An editor callback can tag more operations without a second flush. */
  if (!work.full && graph->entry_tags.size() != entry_count) {
    for (OperationNode *op : graph->entry_tags) {
      work.add(op);
      if (work.verify) {
        work.stock[op] |= op->flag;
        work.inert.erase(op);
      }
    }
  }
  work.choose_scheduler(reader, modified.size(), graph->id_nodes.size(),
                        graph->time_source->layer.deferred_shading.size());
  sparse::collect_pending_edges(graph->time_source);
  /* MIXAR sparse evaluation end */
  invalidate_tagged_evaluated_data(graph);
}

void deg_graph_clear_tags(Depsgraph *graph)
{
  /* Clear any entry tags which haven't been flushed. */
  graph->entry_tags.clear();

  graph->time_source->tagged_for_update = false;
}

}  // namespace blender::deg
