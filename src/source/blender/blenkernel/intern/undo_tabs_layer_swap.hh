/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace undo_tabs {

/* A structural step can move a base between collections or change its
 * restrictions without changing any geometry input. Require the same
 * channel proof as the value publisher, including every private block,
 * but reject even a single changed transform channel. The reader already
 * supplies SYNC, the directional push mask and both pending masks. */
static void note_layer_swap(UndoTabReuse &reuse, Object &ob, const UndoTabReuse::Runs &runs)
{
  /* Used only after the live reader checked every outgoing link and
   * ownership. The swap itself installs the selection and base fields. */
  if (reuse.paired_layers.contains(ob.id.session_uid)) {
    reuse.layer_swaps.add(ob.id.session_uid, unsigned(ID_RECALC_BASE_FLAGS | ID_RECALC_SELECT));
    return;
  }
  Translation delta;
  if (!prove_translation(*runs.source, *runs.target, ob, delta, nullptr,
                         short(-1), true) ||
      delta.transform || delta.rename || !same_tail(runs))
    return;
  unsigned tags = 0;
  if (delta.visibility || delta.rays)
    tags |= ID_RECALC_SHADING | ID_RECALC_BASE_FLAGS | ID_RECALC_PARAMETERS;
  if (delta.selection)
    tags |= ID_RECALC_BASE_FLAGS | ID_RECALC_SELECT;
  reuse.layer_swaps.add(ob.id.session_uid, tags);
}

}  // namespace undo_tabs
