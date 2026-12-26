/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* A partial restore changes only this tab's applied flags. Marking a foreign
 * sculpt stroke applied would cause that tab's redo to skip it. */
static void memfile_mark_applied(UndoStep *us_p)
{
  const uint32_t partial_tab = BKE_undo_tabs_partial_tab();
  auto bookkept = [&](const UndoStep *us_iter) {
    return !BKE_UNDOSYS_TYPE_IS_MEMFILE_SKIP(us_iter->type) &&
           (partial_tab == UNDO_TAB_DOCUMENT || us_iter->mixar_tab_uid == partial_tab);
  };
  for (UndoStep *us_iter = us_p->next; us_iter; us_iter = us_iter->next) {
    if (bookkept(us_iter)) {
      us_iter->is_applied = false;
    }
  }
  for (UndoStep *us_iter = us_p; us_iter; us_iter = us_iter->prev) {
    if (bookkept(us_iter)) {
      us_iter->is_applied = true;
    }
  }
}

/* These graphs live outside the scene graph map. They can refer to
 * replaced data even when the Scene and Main addresses are unchanged. */
static void memfile_release_auxiliary_graphs(Scene &scene)
{
  if (bke::compositor::is_enabled(scene, bke::compositor::ExecutionMode::Preview)) {
    auto &preview = scene.runtime->compositor.preview_depsgraph;
    DEG_graph_free(preview);
    preview = nullptr;
  }
  if (auto &graph = scene.runtime->sequencer.depsgraph) {
    DEG_graph_free(graph);
    graph = nullptr;
  }
}

/* A shared buffer can occur at several positions. Match by ID and piece within the ID. */
static void memfile_future_flags_recompute(MemFile *prev, const MemFile *next)
{
  BLO_memfile_expand(prev);
  BLO_memfile_expand(const_cast<MemFile *>(next));
  MemFileChunk *prior = prev->chunks.first();
  auto compare_run = [&](const MemFileChunk *future) {
    MemFileChunk *first = prior;
    const uint32_t uid = first->id_session_uid;
    do {
      const bool paired = future && future->id_session_uid == uid;
      prior->is_identical_future = uid && paired && future->is_identical &&
                                   prior->buf == future->buf && prior->size == future->size;
      prior = static_cast<MemFileChunk *>(prior->next);
      if (paired) {
        future = static_cast<const MemFileChunk *>(future->next);
      }
    } while (prior && prior->id_session_uid == uid);

    /* The reader checks only the old run, so an added suffix must invalidate its header. */
    while (future && future->id_session_uid == uid) {
      first->is_identical_future = false;
      future = static_cast<const MemFileChunk *>(future->next);
    }
    return future;
  };

  const MemFileChunk *future = next->chunks.first();
  while (prior && (!future || prior->id_session_uid == future->id_session_uid)) {
    future = compare_run(future);
  }
  if (!prior) {
    return;
  }

  /* Index only the unmatched suffix when the ID order changes. */
  Map<uint32_t, const MemFileChunk *> starts;
  for (; future; future = static_cast<const MemFileChunk *>(future->next)) {
    if (future->id_session_uid) {
      starts.add(future->id_session_uid, future);
    }
  }
  while (prior) {
    compare_run(starts.lookup_default(prior->id_session_uid, nullptr));
  }
}

/* Discard marks the whole branch before invoking any free callbacks. Walk
 * each uninterrupted run of dead memfiles once. A surviving foreign memfile
 * ends the run because it can own buffers borrowed by the next survivor.
 * Leave all allocations and pin releases to the individual free callbacks. */
static void memfile_splice_run(UndoStep *last, MemFile *next)
{
  BLO_memfile_expand(next);
  Map<const char *, MemFileChunk *> borrowers;
  if (next) {
    for (MemFileChunk &chunk : next->chunks) {
      if (chunk.is_identical) {
        borrowers.add(chunk.buf, &chunk);
      }
    }
  }
  UndoStep *it = last;
  do {
    auto *dead = reinterpret_cast<MemFileUndoStep *>(it);
    dead->spliced = true;
    if (next) {
      for (MemFileChunk &owner : dead->data->memfile.chunks) {
        if (!owner.is_identical) {
          if (MemFileChunk *borrower = borrowers.lookup_default(owner.buf, nullptr)) {
            /* Several chunks can borrow one buffer. Exactly one inherits it. */
            BLI_assert(borrower->is_identical);
            borrower->is_identical = false;
            owner.is_identical = true;
            next->size += borrower->size;
          }
        }
      }
    }
    it = BKE_undosys_step_same_type_prev(it);
  } while (it && it->mixar_abandoned);
  if (!it) {
    return;
  }
  auto &previous = reinterpret_cast<MemFileUndoStep *>(it)->data->memfile;
  if (!next) {
    BLO_memfile_clear_future(&previous);
    return;
  }
  memfile_future_flags_recompute(&previous, next);
}

static void memfile_undosys_step_free(UndoStep *step)
{
  auto *us = reinterpret_cast<MemFileUndoStep *>(step);
  if (!us->spliced) {
    UndoStep *prev = BKE_undosys_step_same_type_prev(step);
    auto *successor = reinterpret_cast<MemFileUndoStep *>(BKE_undosys_step_same_type_next(step));
    MemFile *next = successor ? &successor->data->memfile : nullptr;
    const size_t before = next ? next->size : 0;
    if (step->mixar_abandoned && prev && prev->mixar_abandoned) {
      memfile_splice_run(step, next);
      prev = nullptr;
    }
    else if (next) {
      UndoSample merge_sample(UndoSample::Merge);
      BLO_memfile_merge(&us->data->memfile, next);
    }
    if (next) {
      successor->data->undo_size += next->size - before;
      successor->step.data_size += next->size - before;
    }
    if (prev && (next || step->mixar_abandoned)) {
      auto &previous = reinterpret_cast<MemFileUndoStep *>(prev)->data->memfile;
      if (next) {
        memfile_future_flags_recompute(&previous, next);
      }
      else {
        BLO_memfile_clear_future(&previous);
      }
    }
  }
  BKE_memfile_undo_free(us->data);
}

static const MemFile *memfile_compact(const UndoStep *step)
{
  const auto *us = reinterpret_cast<const MemFileUndoStep *>(step);
  return us->data ? &us->data->memfile : nullptr;
}
