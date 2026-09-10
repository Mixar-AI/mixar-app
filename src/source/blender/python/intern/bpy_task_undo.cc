/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_undo.hh"
#include "../BPY_parallel_diagnostic.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_undo_system.hh"
#include "BLI_threads.h"
#include "DNA_windowmanager_types.h"
#include "ED_undo.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "bpy_capi_utils.hh"
#include "bpy_task_admission.hh"
#include <algorithm>
#include <limits>

bool BPYTaskUndo::begin() {
  if (!enabled_) {
    return true;
  }
  if (!BLI_thread_is_main() ||
      !((G.background && BPY_parallel_diagnostic_active()) ||
        BPY_parallel_gui_no_gil()) ||
      !BPY_task_host_active() || !BPY_task_batch_active()) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Batch undo requires admitted Main host and batch ownership");
    return false;
  }
  context_ = BPY_context_get();
  auto *wm = context_ ? CTX_wm_manager(context_) : nullptr;
  if (!wm || U.undosteps < 2 || !(U.uiflag & USER_GLOBALUNDO) ||
      !ED_undo_is_memfile_compatible(context_)) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Batch undo requires global undo, at least two steps and "
                    "memfile-compatible context");
    return false;
  }
  if (!wm->runtime->undo_stack) {
    wm->runtime->undo_stack = BKE_undosys_stack_create();
  }
  stack_ = wm->runtime->undo_stack;
  if (stack_->step_init || stack_->group_level || wm->op_undo_depth) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Batch undo cannot nest in another undo operation");
    return false;
  }
  // Explicit type prevents a context-dependent editor undo backend from
  // recording only one part of the shared scene. Capture actual current data,
  // including Main edits that were never represented by a prior undo step.
  const auto result = BKE_undosys_step_push_with_type(
      stack_, context_, "Before Parallel Scripts", BKE_UNDOSYS_TYPE_MEMFILE);
  if (!(result & UNDO_PUSH_RET_SUCCESS)) {
    PyErr_SetString(PyExc_RuntimeError, "Could not record batch undo baseline");
    return false;
  }
  epoch_ = BKE_mixar_task_access_registry().snapshot().epoch;
  manager_uid_ = wm->id.session_uid;
  return true;
}

PyObject *BPYTaskUndo::finish() {
  if (!enabled_) {
    return Py_NewRef(Py_None);
  }
  if (!BLI_thread_is_main() ||
      BKE_mixar_task_access_registry().snapshot().epoch != epoch_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Scene changed during batch undo ownership");
    return PyErr_GetRaisedException();
  }
  auto *wm = CTX_wm_manager(context_);
  if (!wm || wm->id.session_uid != manager_uid_ ||
      wm->runtime->undo_stack != stack_ || !stack_->step_active ||
      stack_->step_active->type != BKE_UNDOSYS_TYPE_MEMFILE ||
      stack_->step_active->skip || !ED_undo_is_memfile_compatible(context_) ||
      stack_->step_init || stack_->group_level || wm->op_undo_depth) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Batch ended outside a compatible chronological undo boundary");
    return PyErr_GetRaisedException();
  }
  // User checkpoints may have pruned the initial baseline. Never retain or
  // dereference that old UndoStep: the latest live memfile is our predecessor.
  UndoStep *before = stack_->step_active;
  const auto result = BKE_undosys_step_push_with_type(
      stack_, context_, "Parallel Scripts", BKE_UNDOSYS_TYPE_MEMFILE);
  if (!(result & UNDO_PUSH_RET_SUCCESS) ||
      stack_->step_active->prev != before) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Completed edits could not be recorded for batch undo");
    return PyErr_GetRaisedException();
  }
  // The ordinary limiter can discard the baseline when the final step alone
  // exceeds the byte budget. Reserve this pair: an enabled batch undo must
  // remain usable even for a batch larger than the configured history budget.
  const size_t after_size = stack_->step_active->data_size;
  const size_t pair_size =
      before->data_size > std::numeric_limits<size_t>::max() - after_size
          ? std::numeric_limits<size_t>::max()
          : before->data_size + after_size;
  const size_t memory_limit =
      U.undomemory ? std::max(size_t(U.undomemory) * 1024 * 1024, pair_size)
                   : 0;
  BKE_undosys_stack_limit_steps_and_memory(stack_, U.undosteps, memory_limit);
  recorded_ = stack_->step_active && stack_->step_active->prev == before;
  WM_file_tag_modified();
  if (!recorded_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Undo limits removed the batch baseline");
    return PyErr_GetRaisedException();
  }
  return Py_NewRef(Py_None);
}
