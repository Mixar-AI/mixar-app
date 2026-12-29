/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Evaluation engine entry-points for Depsgraph Engine.
 */

#include <atomic>
#include <memory>

#include "BKE_scene.hh"

#include "DNA_scene_types.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"
#include "DEG_depsgraph_writeback_sync.hh"

#include "intern/eval/deg_eval.h"
#include "intern/eval/deg_eval_flush.h"

#include "intern/node/deg_node.hh"
/* MIXAR sparse evaluation begin */
#include "BLI_time.hh"
#include "BLI_mixar_graph_stats.hh"
#include "WM_stall_monitor.hh"
#include "intern/node/deg_node_time.hh"
/* MIXAR sparse evaluation end */
#include "intern/node/deg_node_operation.hh"

#include "intern/depsgraph.hh"
#include "intern/depsgraph_tag.hh"

namespace blender {

/* MIXAR sparse evaluation begin. Reject re-entry before touching time, tags or task state. */
namespace {
struct EvaluationGuard {
  std::shared_ptr<std::atomic_flag> flag;
  bool acquired;
  explicit EvaluationGuard(deg::Depsgraph *graph)
      : flag(graph->time_source->work.evaluating), acquired(!flag->test_and_set())
  {
  }
  ~EvaluationGuard()
  {
    if (acquired) {
      flag->clear();
    }
  }
};
}  // namespace
/* MIXAR sparse evaluation end */

static void deg_flush_updates_and_refresh(deg::Depsgraph *deg_graph,
                                          const DepsgraphEvaluateSyncWriteback sync_writeback)
{
  BLI_assert(!deg_graph->need_update_relations);

  /* Update the time on the cow scene. */
  if (deg_graph->scene_cow) {
    BKE_scene_frame_set(deg_graph->scene_cow, deg_graph->frame);
  }

  /* MIXAR sparse evaluation begin */
  const bool trace = deg::sparse::enabled("MIXAR_DEG_EVAL_TRACE");
  const double start = trace ? BLI_time_now_seconds() : 0;
  /* MIXAR sparse evaluation end */
  {
    Mixar_StallScope scope("depsgraph", "flush updates");
    deg::graph_tag_ids_for_visible_update(deg_graph);
    deg::deg_graph_flush_updates(deg_graph);
  }
  BLI_assert(deg_graph->sync_writeback_callbacks.is_empty());
  deg_graph->sync_writeback = sync_writeback;
  /* MIXAR sparse evaluation begin */
  const bool evaluating = !deg_graph->entry_tags.is_empty();
  if (deg_graph->mode == DAG_EVAL_VIEWPORT && graph_stats::watches(*deg_graph)) {
    graph_stats::evaluations += evaluating;
  }
  const double flushed = trace ? BLI_time_now_seconds() : 0;
  {
    Mixar_StallScope scope("depsgraph", "evaluate refresh");
    deg::deg_evaluate_on_refresh(deg_graph);
  }
  if (trace && evaluating) {
    fprintf(stderr,
            "MIXAR_DEG_EVAL path=%s flush_ms=%.4f eval_ms=%.4f\n",
            deg_graph->time_source->work.full ? "full" : "sparse",
            (flushed - start) * 1000,
            (BLI_time_now_seconds() - flushed) * 1000);
  }
  /* MIXAR sparse evaluation end */

  if ((deg_graph->sync_writeback == DEG_EVALUATE_SYNC_WRITEBACK_YES) && deg_graph->is_active) {
    for (std::function<void()> &fn : deg_graph->sync_writeback_callbacks) {
      fn();
    }
  }
  deg_graph->sync_writeback = DEG_EVALUATE_SYNC_WRITEBACK_NO;
  deg_graph->sync_writeback_callbacks.clear();
}

void DEG_evaluate_on_refresh(Depsgraph *graph, const DepsgraphEvaluateSyncWriteback sync_writeback)
{
  deg::Depsgraph *deg_graph = reinterpret_cast<deg::Depsgraph *>(graph);
  /* MIXAR sparse evaluation begin */
  EvaluationGuard guard(deg_graph);
  if (!guard.acquired) {
    return;
  }
  /* MIXAR sparse evaluation end */
  const Scene *scene = DEG_get_input_scene(graph);
  const float frame = BKE_scene_frame_get(scene);
  const float ctime = BKE_scene_ctime_get(scene);

  if (deg_graph->frame != frame || ctime != deg_graph->ctime) {
    deg_graph->tag_time_source();
    deg_graph->frame = frame;
    deg_graph->ctime = ctime;
  }
  else if (scene->id.recalc & ID_RECALC_FRAME_CHANGE) {
    /* Comparing depsgraph & scene frame fails in the case of undo,
     * since the undo state is stored before updates from the frame change have been applied.
     * In this case reading back the undo state will behave as if no updates on frame change
     * is needed as the #Depsgraph.ctime & frame will match the values in the input scene.
     * Use #ID_RECALC_FRAME_CHANGE to detect that recalculation is necessary. see: #66913. */
    deg_graph->tag_time_source();
  }

  deg_flush_updates_and_refresh(deg_graph, sync_writeback);
}

void DEG_evaluate_on_framechange(Depsgraph *graph,
                                 float frame,
                                 const DepsgraphEvaluateSyncWriteback sync_writeback)
{
  deg::Depsgraph *deg_graph = reinterpret_cast<deg::Depsgraph *>(graph);
  /* MIXAR sparse evaluation begin */
  EvaluationGuard guard(deg_graph);
  if (!guard.acquired) {
    return;
  }
  /* MIXAR sparse evaluation end */
  const Scene *scene = DEG_get_input_scene(graph);

  deg_graph->tag_time_source();
  deg_graph->frame = frame;
  deg_graph->ctime = BKE_scene_frame_to_ctime(scene, frame);
  deg_flush_updates_and_refresh(deg_graph, sync_writeback);
}

}  // namespace blender
