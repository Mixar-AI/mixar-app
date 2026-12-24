/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

void schedule_sparse_stage(DepsgraphEvalState *state, TaskPool *pool)
{
  /* Collect roots while the counters are hot. Finish initializing every pending count
   * before even a NOOP can schedule its children. */
  Ready roots;
  for (OperationNode *node : stage_nodes(state)) {
    calculate_pending_parents_for_node(state, node);
    if (!node->num_links_pending && (node->flag & DEPSOP_FLAG_NEEDS_UPDATE)) {
      roots.append(node);
    }
  }
  state->need_update_pending_parents = state->stage == EvaluationStage::COPY_ON_EVAL;
  Ready ready;
  for (OperationNode *node : roots) {
    schedule_node(state, node, false, [&](OperationNode *op) { ready.append(op); });
  }
  push_ready(pool, ready);
}
