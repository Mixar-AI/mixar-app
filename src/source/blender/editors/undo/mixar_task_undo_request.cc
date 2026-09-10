/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_undo_request.hh"
#include "../../python/BPY_task_lifecycle.hh"
#include "BKE_context.hh"
#include "BKE_mixar_task_admission.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_undo_system.hh"
#include "BLI_threads.h"
#include "DNA_windowmanager_types.h"
#include "ED_outliner.hh"
#include "ED_undo.hh"
#include "WM_api.hh"
#include <new>
#include <utility>

namespace {
bool direction_ticket = false; // Main only, consumed before undo pre-handlers.
struct Ticket {
  Ticket() { direction_ticket = true; }
  ~Ticket() { direction_ticket = false; }
};
UndoStep *target_step(UndoStack *stack, bool redo) {
  auto *step = stack ? stack->step_active : nullptr;
  if (!step || step->type != BKE_UNDOSYS_TYPE_MEMFILE) {
    return nullptr;
  }
  do {
    step = redo ? step->next : step->prev;
    if (!step || step->type != BKE_UNDOSYS_TYPE_MEMFILE) {
      return nullptr;
    }
  } while (step->skip);
  return step;
}
bool boundary_valid(bContext *C, wmWindowManager *wm) {
  auto *stack = wm ? wm->runtime->undo_stack : nullptr;
  return stack && !stack->step_init && !stack->group_level &&
         !wm->op_undo_depth && ED_undo_is_memfile_compatible(C);
}
class UndoAction final : public BPYTaskNativeAction {
  const unsigned int wm_uid_;
  const uint64_t epoch_;
  const bool redo_, refresh_;

public:
  UndoAction(unsigned int wm_uid, uint64_t epoch, bool redo, bool refresh)
      : wm_uid_(wm_uid), epoch_(epoch), redo_(redo), refresh_(refresh) {}
  bool execute(bContext *C) override {
    if (!C || BPY_task_transition_blocked() ||
        BKE_mixar_task_access_registry().snapshot().epoch != epoch_) {
      return false;
    }
    BKE_MixarTaskTransitionScope transition;
    if (!transition) {
      return false;
    }
    // Reserve before killing queued/running WM work: its callbacks cannot
    // admit scripts or start new native jobs while undo is replacing data.
    auto *wm = CTX_wm_manager(C);
    if (!wm || wm->id.session_uid != wm_uid_) {
      return false;
    }
    WM_jobs_kill_all(wm);
    if (BKE_mixar_task_admission().reserved_jobs() != 0 ||
        !boundary_valid(C, wm)) {
      return false;
    }
    auto *stack = wm->runtime->undo_stack;
    UndoStep *target = target_step(stack, redo_);
    if (!target) {
      return false;
    }
    if (refresh_) {
      WM_operator_stack_clear(wm);
    }
    {
      Ticket ticket; // No callbacks before the synchronous direction entry.
      if (redo_) {
        ED_undo_redo(C);
      } else {
        ED_undo_pop(C);
      }
    }
    wm = CTX_wm_manager(C);
    if (!wm || wm->runtime->undo_stack != stack ||
        stack->step_active != target) {
      return false;
    }
    if (refresh_) {
      WM_operator_stack_clear(wm);
      if (auto *win = CTX_wm_window(C)) {
        WM_event_add_mousemove(win);
      }
      ED_outliner_select_sync_from_all_tag(C);
    }
    return true;
  }
};
} // namespace

bool ED_mixar_task_undo_direction_allowed() {
  if (!BLI_thread_is_main()) {
    return false;
  }
  if (direction_ticket) {
    return std::exchange(direction_ticket, false);
  }
  return !BPY_task_transition_blocked();
}

MixarUndoRequest ED_mixar_task_undo_request(bContext *C, bool redo,
                                            bool refresh) {
  if (!BLI_thread_is_main()) {
    return MixarUndoRequest::Rejected;
  }
  if (!BPY_task_lifecycle_active()) {
    return BPY_task_transition_blocked() ? MixarUndoRequest::Rejected
                                         : MixarUndoRequest::Inactive;
  }
  if (!C || !BPY_task_transition_capture_allowed()) {
    return MixarUndoRequest::Rejected;
  }
  auto *wm = CTX_wm_manager(C);
  if (!boundary_valid(C, wm)) {
    return MixarUndoRequest::Rejected;
  }
  try {
    std::unique_ptr<BPYTaskNativeAction> action = std::make_unique<UndoAction>(
        wm->id.session_uid, BKE_mixar_task_access_registry().snapshot().epoch,
        redo, refresh);
    return BPY_task_defer_action(action) ? MixarUndoRequest::Deferred
                                         : MixarUndoRequest::Rejected;
  } catch (const std::bad_alloc &) {
    return MixarUndoRequest::Rejected;
  }
}
