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
