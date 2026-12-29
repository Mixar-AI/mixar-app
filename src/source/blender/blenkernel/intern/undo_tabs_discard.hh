/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside blender in undo_system.cc. The replacement is already linked:
 * its encode has joined all workers and it may borrow the discarded tail's
 * chunks. Never use step_active to infer the old cursor after publishing it. */
static void undosys_tab_discard_redo(UndoStack *ustack,
                                     UndoStep *last,
                                     const UndoStep *stands,
                                     const uint32_t tab)
{
  /* Above the newest visible step, hidden checkpoints belong to an open
   * group or the incoming mode edit. Below it they go with the dead branch.
   * Visit newest first so a memfile always merges into a surviving successor.
   * A surviving mode step already skips retired files when finding its base. */
  UndoStep *oldest = nullptr;
  for (UndoStep *it = last; it && it != stands; it = it->prev) {
    if (it->mixar_tab_uid != tab) {
      continue;
    }
    if (oldest || !it->skip) {
      it->mixar_abandoned = true;
      oldest = it;
    }
  }
  if (!oldest) {
    return;
  }

  /* A foreign memfile still contains the tab's discarded state. Its position
   * is a boundary for the next tab undo, never a new step of that tab. Also
   * cover an implicit cursor at the old tip. A snapshot explicitly standing
   * on a surviving step already has the right predecessor. */
  UndoStep *anchor = nullptr;
  bool visible = false;
  for (UndoStep *it = oldest; it != last->next; it = it->next) {
    if (it->mixar_abandoned) {
      visible |= !it->skip;
      continue;
    }
    if (it->mixar_tab_uid == tab || !visible) {
      continue;
    }
    if (it->type == BKE_UNDOSYS_TYPE_MEMFILE) {
      anchor = it;
    }
    if (anchor) {
      if (!it->mixar_cursors) {
        it->mixar_cursors = MEM_new<TabCursors>(__func__);
      }
      auto *snapshot = static_cast<TabCursors *>(it->mixar_cursors);
      UndoStep **cursor = snapshot->lookup_ptr(tab);
      if (!cursor || (*cursor)->mixar_abandoned) {
        snapshot->add_overwrite(tab, anchor);
      }
    }
  }

  for (UndoStep *it = last, *prev; it && it != stands; it = prev) {
    prev = it->prev;
    if (!it->mixar_abandoned) {
      continue;
    }
    if (it->next) {
      /* Removing a separator must not splice accumulating stroke runs or
       * permit a reader shortcut across a full reload barrier. */
      it->next->mixar_break_before = true;
      it->next->mixar_mode_barrier |= it->mixar_mode_barrier ||
                                      it->type != BKE_UNDOSYS_TYPE_MEMFILE;
      it->next->use_old_bmain_data &= it->use_old_bmain_data;
    }
    if (it == ustack->step_active) {
      /* Only possible at dyntopo initialization, before the new stroke. */
      ustack->step_active = prev;
    }
    undosys_step_free_and_unlink(ustack, it);
  }
}

/* BM_log_entry_drop can only unlink a prefix or suffix. At the start of a
 * dynamic-topology stroke, match Blender's push_init redo truncation, before
 * BM_log_entry_add appends to that same log (possibly from a worker). */
void BKE_undo_tabs_begin_dyntopo(UndoStack *ustack)
{
  const uint32_t tab = ustack->step_init->mixar_tab_uid;
  if (tab != UNDO_TAB_DOCUMENT && BKE_undo_tabs_enabled() && !g_undo_callback_running &&
      !BKE_undo_tabs_partial_active())
  {
    undosys_tab_discard_redo(
        ustack, ustack->steps.last(), BKE_undosys_tab_cursor(ustack, tab), tab);
  }
}
