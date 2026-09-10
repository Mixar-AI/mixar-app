/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_mixar_task_mesh.hh"
#include "bpy_task_mesh_transfer.hh"

inline bool BPY_task_mesh_result(const MixarMeshMutationResult &result) {
  using blender::mixar::parallel::NativeAdmissionStatus;
  switch (result.admission) {
  case NativeAdmissionStatus::Granted:
    break;
  case NativeAdmissionStatus::Conflict:
  case NativeAdmissionStatus::Retiring:
    PyErr_SetString(PyExc_BlockingIOError,
                    "Native mesh access is temporarily unavailable");
    return false;
  case NativeAdmissionStatus::StaleHandle:
  case NativeAdmissionStatus::StaleEpoch:
    PyErr_SetString(PyExc_ReferenceError,
                    "Native mesh handle or scene epoch has expired");
    return false;
  default:
    PyErr_SetString(PyExc_RuntimeError, "Native mesh access was not admitted");
    return false;
  }
  if (!result.valid_mesh) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Mesh transfer does not support this datablock or mode");
    return false;
  }
  if (!result.size_match) {
    PyErr_Format(PyExc_ValueError,
                 "Mesh transfer requires %lld coordinate values",
                 int64_t(result.vertices) * 3LL);
    return false;
  }
  if (!result.journal_admitted) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Task change journal cannot admit this mesh write");
    return false;
  }
  return true;
}

template <typename Operation>
bool BPY_task_mesh_detached(BPYTaskNativeCheckpoint checkpoint,
                            BPYTaskConflictWait waiting, Operation operation) {
  MixarMeshMutationResult result{};
  bool cancelled = false, failed = false, timed_out = false,
       pinned_wait = false;
  Py_BEGIN_ALLOW_THREADS try {
    cancelled =
        checkpoint.before_access && !checkpoint.before_access(checkpoint.data);
    auto &registry = BKE_mixar_task_access_registry();
    while (!cancelled) {
      if (waiting.enabled) {
        cancelled = waiting.cancelled && waiting.cancelled->load();
        timed_out = std::chrono::steady_clock::now() >= waiting.deadline;
        if (cancelled || timed_out) {
          break;
        }
      }
      const uint64_t token = waiting.enabled ? registry.change_token() : 0;
      result = operation();
      if (!waiting.enabled ||
          result.admission !=
              blender::mixar::parallel::NativeAdmissionStatus::Conflict) {
        break;
      }
      if (waiting.conflicts) {
        ++*waiting.conflicts;
      }
      /* The failed operation has released its pin/lease. Poll cancellation at
       * most every 10ms; resource releases wake us immediately. */
      const auto wake =
          std::min(waiting.deadline, std::chrono::steady_clock::now() +
                                         std::chrono::milliseconds(10));
      if (registry.wait_for_change(token, wake) ==
          blender::mixar::parallel::NativeWaitStatus::PinnedCaller) {
        pinned_wait = true;
        break;
      }
    }
  } catch (...) {
    failed = true;
  }
  /* Operation RAII has released every lease and pin BEFORE reattachment. */
  Py_END_ALLOW_THREADS if (cancelled) {
    PyErr_SetString(PyExc_InterruptedError,
                    "Native mesh transfer cancelled before access");
    return false;
  }
  if (failed) {
    PyErr_SetString(PyExc_RuntimeError, "Native mesh transfer failed");
    return false;
  }
  if (timed_out || pinned_wait) {
    PyErr_SetString(timed_out ? PyExc_TimeoutError : PyExc_RuntimeError,
                    timed_out
                        ? "Native mesh conflict wait timed out"
                        : "Native mesh wait cannot retain a lifetime pin");
    return false;
  }
  return BPY_task_mesh_result(result);
}
