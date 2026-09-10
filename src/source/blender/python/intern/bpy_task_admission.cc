/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_admission.hh"
#include "../BPY_parallel_diagnostic.hh"
#include "../BPY_task_window_loop.hh"
#include "BKE_mixar_task_admission.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "bpy_task_main_frame.hh"
#include "bpy_task_mesh_transfer.hh"

namespace {
thread_local BPYTaskAdmissionScope *current = nullptr;
thread_local unsigned main_legacy_depth = 0;
thread_local unsigned invalidation_depth = 0;

} // namespace
BPYTaskRNAInvalidationScope::BPYTaskRNAInvalidationScope() {
  BLI_assert(BLI_thread_is_main());
  ++invalidation_depth;
  ++main_legacy_depth;
}
BPYTaskRNAInvalidationScope::~BPYTaskRNAInvalidationScope() {
  --main_legacy_depth;
  --invalidation_depth;
}
BPYTaskAdmissionScope::BPYTaskAdmissionScope() : previous_(current) {
  BLI_assert(!BLI_thread_is_main());
  current = this;
}
BPYTaskAdmissionScope::~BPYTaskAdmissionScope() {
  BLI_assert(current == this);
  current = previous_;
}
bool BPY_task_admission_active() { return current != nullptr; }
bool BPY_task_main_legacy_active() {
  return BLI_thread_is_main() && main_legacy_depth != 0;
}
int BPY_task_rna_legacy_check() {
  if (BPY_task_mesh_transfer_active()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "RNA operation is not admitted in this worker scope");
    return -1;
  }
  return 0;
}

bool BPYTaskLegacyScope::enter() {
  BLI_assert(!retained_ && !retained_main_);
  if (BLI_thread_is_main()) {
    if (BPY_task_unmanaged_blocked()) {
      PyErr_SetString(PyExc_RuntimeError,
                      "Unclassified Main RNA entry is excluded by parallel "
                      "batch admission");
      return false;
    }
    // Host preparation may use Main RNA, but must return from every legacy
    // native frame before starting workers. A __float__/other Python callback
    // must not start a batch beneath an unclassified native continuation.
    if (!BPY_task_main_access_active()) {
      ++main_legacy_depth;
      retained_main_ = true;
    }
    return true;
  }
  if (BPY_parallel_gui_no_gil() || BPY_task_admission_active() ||
      !BKE_mixar_task_admission().try_legacy()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Legacy RNA entry is excluded by parallel batch admission");
    return false;
  }
  retained_ = true;
  return true;
}
BPYTaskLegacyScope::~BPYTaskLegacyScope() {
  if (retained_main_) {
    BLI_assert(BLI_thread_is_main() && main_legacy_depth > 0);
    --main_legacy_depth;
  }
  if (retained_) {
    BKE_mixar_task_admission().end_legacy();
  }
}
bool BPYTaskBatchScope::enter() {
  BLI_assert(!retained_);
  if (!BLI_thread_is_main() || main_legacy_depth != 0 ||
      BPY_task_main_frame_busy() || BPY_task_window_loop_owned() ||
      !BKE_mixar_task_admission().try_batch()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Parallel batch requires idle legacy RNA, no native jobs "
                    "and no active batch");
    return false;
  }
  retained_ = true;
  return true;
}
BPYTaskBatchScope::~BPYTaskBatchScope() {
  if (retained_) {
    BKE_mixar_task_admission().end_batch();
  }
}
bool BPYTaskHostScope::enter() {
  BLI_assert(!retained_);
  if (!BLI_thread_is_main() || main_legacy_depth != 0 ||
      BPY_task_main_frame_busy() || BPY_task_window_loop_owned() ||
      !BKE_mixar_task_admission().try_host()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Host session requires idle legacy RNA, no native jobs and "
                    "no host or batch");
    return false;
  }
  retained_ = true;
  return true;
}
BPYTaskHostScope::~BPYTaskHostScope() {
  if (retained_) {
    BKE_mixar_task_admission().end_host();
  }
}
bool BPY_task_host_active() { return BKE_mixar_task_admission().host_active(); }
bool BPY_task_batch_active() {
  return BKE_mixar_task_admission().batch_active();
}
bool BPY_task_unmanaged_blocked() {
  if (invalidation_depth) { return true; }
  return BLI_thread_is_main()
             ? BKE_mixar_task_admission().batch_active() &&
                   !BPY_task_main_access_active()
             : BPY_parallel_gui_no_gil() ||
                   BKE_mixar_task_admission().exclusion_active();
}
