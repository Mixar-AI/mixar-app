/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
/* Included inside deg_eval.cc's anonymous namespace. */

Span<OperationNode *> stage_nodes(DepsgraphEvalState *state)
{
  auto &work = state->graph->time_source->work;
  if (work.stock_schedule()) {
    return state->graph->operations;
  }
  auto &list = state->stage == EvaluationStage::COPY_ON_EVAL ? work.copies : work.dirty;
  return Span<OperationNode *>(list.data(), int64_t(list.size()));
}

void verify_stage(DepsgraphEvalState *state)
{
  auto &work = state->graph->time_source->work;
  if (!work.verify || work.full) {
    return;
  }
  auto plan = [&](const auto &ops, bool stock) {
    DepsgraphEvalState probe;
    probe.graph = state->graph;
    probe.stage = state->stage;
    return sparse::Plan<OperationNode>(
        ops,
        [&](OperationNode *op) {
          return (stock ? work.stock.contains(op) : bool(op->flag & DEPSOP_FLAG_NEEDS_UPDATE)) &&
                 check_operation_node_visible(&probe, op);
        },
        [](OperationNode *op, auto visit) {
          for (Relation *rel : op->inlinks) {
            if (rel->from->type == NodeType::OPERATION && !(rel->flag & RELATION_FLAG_CYCLIC)) {
              visit(static_cast<OperationNode *>(rel->from));
            }
          }
        },
        [&](OperationNode *op, auto visit) {
          const Span<Relation *> children = stock ?
                                                Span<Relation *>(op->outlinks) :
                                                sparse::outgoing(state->graph->time_source, op);
          for (Relation *rel : children) {
            if (!(rel->flag & RELATION_FLAG_CYCLIC)) {
              visit(static_cast<OperationNode *>(rel->to));
            }
          }
        },
        [&](OperationNode *op) { return need_evaluate_operation_at_stage(&probe, op); });
  };
  auto expected = plan(state->graph->operations, true);
  const auto stock_count = expected.runs.size();
  std::vector<OperationNode *> omitted;
  /* Project out only independently validated idempotent callbacks after planning
   * the full graph. They still participate in the stock parent constraints. */
  for (OperationNode *op : work.inert) {
    if (expected.runs.erase(op)) {
      omitted.push_back(op);
    }
    expected.waiting.erase(op);
  }
  const auto proposed = plan(stage_nodes(state), false);
  /* The copy stage discards pending counts. Other stages can inherit them. */
  const bool match = state->stage == EvaluationStage::COPY_ON_EVAL ?
                         proposed.unique && expected.runs == proposed.runs :
                         expected.matches(proposed);
  fprintf(stderr,
          "MIXAR_DEG_EVAL stage=%d result=%s full=%zu sparse=%zu\n",
          int(state->stage),
          match ? "ok" : "mismatch",
          stock_count,
          proposed.runs.size());
  if (match) {
    for (OperationNode *op : expected.runs) {
      work.stock.erase(op);
    }
    for (OperationNode *op : omitted) {
      work.stock.erase(op);
    }
  }
  else {
    for (auto [op, flags] : work.stock) {
      op->flag |= flags & (DEPSOP_FLAG_NEEDS_UPDATE | DEPSOP_FLAG_FLUSH);
    }
    work.full = work.reseed = work.clear_all = true;
    /* Counts may have been inherited from an earlier stage. Reconstruct from the live
     * unconsumed flags before pushing any more tasks. */
    state->need_update_pending_parents = true;
  }
}

/* A view layer releases one flags operation per base via a NOOP. Feed ready callbacks
 * to the pool in chunks. Only the normal scheduler may admit work into a chunk, including
 * children released by the last parent. Keep independent expensive work parallel. */
using Ready = Vector<OperationNode *, 16>;

void push_ready(TaskPool *pool, Span<OperationNode *> ready);

void run_batch(TaskPool *pool, void *data)
{
  auto *state = static_cast<DepsgraphEvalState *>(BLI_task_pool_user_data(pool));
  Ready &batch = *static_cast<Ready *>(data);
  for (int64_t i = 0; i < batch.size(); ++i) {
    OperationNode *op = batch[i];
    evaluate_node(state, op);
    schedule_children(state, op, [&](OperationNode *child) {
      if (ELEM(child->opcode, OperationCode::VISIBILITY, OperationCode::SYNCHRONIZE_TO_ORIGINAL)) {
        batch.append(child);
      }
      else {
        BLI_task_pool_push(pool, deg_task_run_func, child, false, nullptr);
      }
    });
  }
}

void push_ready(TaskPool *pool, Span<OperationNode *> ready)
{
  Ready *batch = nullptr;
  auto submit = [&]() {
    BLI_task_pool_push(pool, run_batch, batch, true, [](TaskPool *, void *data) {
      MEM_delete(static_cast<Ready *>(data));
    });
    batch = nullptr;
  };
  for (OperationNode *op : ready) {
    if (!ELEM(op->opcode,
              OperationCode::OBJECT_BASE_FLAGS,
              OperationCode::VISIBILITY,
              OperationCode::SYNCHRONIZE_TO_ORIGINAL))
    {
      BLI_task_pool_push(pool, deg_task_run_func, op, false, nullptr);
      continue;
    }
    if (!batch) {
      batch = MEM_new<Ready>(__func__);
      batch->reserve(128);
    }
    batch->append(op);
    if (batch->size() == 128) {
      submit();
    }
  }
  if (batch) {
    submit();
  }
}

void finish_work(DepsgraphEvalState *state)
{
  Depsgraph *graph = state->graph;
  auto &work = graph->time_source->work;
  /* Count owners of executed operations once across workers and stages. Visible
   * updates, flushed tags and the list cleared after evaluation can all differ. */
  if (state->evaluated_ids) {
    Set<IDNode *> owners;
    for (const Set<IDNode *> &local : *state->evaluated_ids) {
      for (IDNode *id : local) {
        owners.add(id);
      }
    }
    fprintf(stderr, "MIXAR_DEG_EVAL evaluated_ids=%lld\n", static_cast<long long>(owners.size()));
  }
  /* Visibility may also change in the ordinary stage. Propagate it on the next refresh. */
  if (work.visibility_changed.exchange(false)) {
    graph->need_update_nodes_visibility = true;
    work.visibility_stable = work.direct_dag = false;
  }
  if (!work.stock_schedule()) {
    work.finish([](OperationNode *op) { return op->flag & DEPSOP_FLAG_NEEDS_UPDATE; },
                [](OperationNode *op) {
                  return !op->owner->affects_visible_id &&
                         op->owner->type != NodeType::COPY_ON_EVAL &&
                         !(op->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY);
                });
  }
  /* Subframe simulation can write recalc bits on other objects directly. */
  work.clear_all |= state->need_single_thread_pass.load();
  if (!work.clear_all && int64_t(work.recalc.size()) * 8 < graph->id_nodes.size()) {
    std::sort(work.recalc.begin(), work.recalc.end(), [](const IDNode *a, const IDNode *b) {
      return a->mixar_order < b->mixar_order;
    });
    work.indexed = true;
  }
}
