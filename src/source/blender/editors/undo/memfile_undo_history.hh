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

/**
 * Mixar per-tab undo (review 2026-10-01, R2): a memfile freed between two others
 * (the per-tab step limit frees steps between the tabs' reserves; upstream only
 * ever frees the oldest one or the redo branch). The previous memfile's
 * "identical in the next step" flags were written against the freed one; the
 * undo reader trusts them to keep an ID unchanged, so they are recomputed
 * against the memfile that follows now. A chunk of the next memfile that is not
 * its own (#MemFileChunk::is_identical) shares its buffer with the previous
 * memfile exactly when the bytes are the same: #BLO_memfile_merge hands a buffer
 * the freed memfile owned to the next one and clears that flag, so sharing a
 * buffer still means equal data.
 */
static void memfile_future_flags_recompute(MemFile *prev, const MemFile *next)
{
  /* In-order runs need only pointer comparisons. A borrowed buffer out of
   * position requires the general set lookup, including for the prefix. */
  MemFileChunk *prior = prev->chunks.first();
  bool aligned = true;
  for (const MemFileChunk &chunk : next->chunks) {
    if (chunk.is_identical && (!prior || chunk.buf != prior->buf)) {
      aligned = false;
      break;
    }
    if (prior) {
      prior->is_identical_future = chunk.is_identical;
      prior = static_cast<MemFileChunk *>(prior->next);
    }
  }
  if (aligned) {
    for (; prior; prior = static_cast<MemFileChunk *>(prior->next)) {
      prior->is_identical_future = false;
    }
    return;
  }
  Set<const char *> shared;
  for (const MemFileChunk &chunk : next->chunks) {
    if (chunk.is_identical) {
      shared.add(chunk.buf);
    }
  }
  for (MemFileChunk &chunk : prev->chunks) {
    chunk.is_identical_future = shared.contains(chunk.buf);
  }
}

/* Discard marks the whole branch before invoking any free callbacks. Walk
 * each uninterrupted run of dead memfiles once. A surviving foreign memfile
 * ends the run because it can own buffers borrowed by the next survivor.
 * Leave all allocations and pin releases to the individual free callbacks. */
static void memfile_splice_run(UndoStep *last, MemFile *next)
{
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
  /* An inherited buffer cannot belong to previous. Every remaining
   * borrower spans the gap. Include every alias in the predecessor. */
  for (MemFileChunk &chunk : previous.chunks) {
    const auto *borrower = borrowers.lookup_default(chunk.buf, nullptr);
    chunk.is_identical_future = borrower && borrower->is_identical;
  }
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
