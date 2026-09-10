/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_window_loop.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "bpy_capi_utils.hh"
#include <new>
#include <thread>

namespace {
struct State {
  std::shared_ptr<void> keepalive; // Last native data destroyed.
  std::unique_ptr<BPYTaskLifecycle> owner;
  BPYTaskWindowCompletion completion;
  PyObject *frame_error = nullptr;
  bool attempted = false, persisted = false, failed = false;
  ~State() { Py_XDECREF(frame_error); }
};
std::unique_ptr<State> active;
bool busy = false; // Remains true even while active's final references die.
std::unique_ptr<BPYTaskWindowRequest> pending;
uint64_t pending_epoch = 0;
bool starting = false;

struct Attachment {
  PyGILState_STATE gil = PyGILState_Ensure();
  PyObject *saved = PyErr_GetRaisedException();
  ~Attachment() {
    PyErr_SetRaisedException(saved);
    PyGILState_Release(gil);
  }
};
struct Context {
  bContext *C;
  explicit Context(bContext *C) : C(C) { bpy_context_set(C, nullptr); }
  ~Context() { bpy_context_clear(C, nullptr); }
};
struct Busy {
  Busy() { busy = true; }
  ~Busy() { busy = false; }
};
void capture_failure(State &state) {
  if (!PyErr_Occurred()) {
    PyErr_SetString(PyExc_RuntimeError, "Parallel window frame failed");
  }
  PyObject *error = PyErr_GetRaisedException();
  if (!state.frame_error) {
    state.frame_error = error;
  } else {
    Py_XDECREF(error);
  }
  state.failed = true;
}

bool complete(State &state, bContext *C) {
  Context context(C); // Workers have joined; the host still owns persistence.
  if (!state.attempted) {
    state.attempted = true;
    state.persisted = state.owner->visit_result([&](PyObject *batch,
                                                    PyObject *final_error) {
      PyObject *error = final_error ? final_error : state.frame_error;
      bool ok = false;
      try {
        ok = state.completion(batch, error);
      } catch (...) {
        PyErr_SetString(PyExc_RuntimeError, "Parallel window completion threw");
      }
      ok = ok && !PyErr_Occurred();
      if (!ok && !PyErr_Occurred()) {
        PyErr_SetString(PyExc_RuntimeError,
                        "Parallel window completion failed");
      }
      PyObject *completion_error = PyErr_GetRaisedException();
      // DisplayException does not turn a user SystemExit into process exit.
      if (completion_error) {
        PyErr_DisplayException(completion_error);
      } else if (error) {
        PyErr_DisplayException(error);
      }
      state.failed |= !ok || error != nullptr;
      Py_XDECREF(completion_error);
      state.completion =
          {}; // Captured Python references die under the host/guard.
      Py_CLEAR(state.frame_error);
      return ok;
    });
    if (PyErr_Occurred()) {
      state.failed = true;
      PyObject *error = PyErr_GetRaisedException();
      PyErr_DisplayException(error);
      Py_XDECREF(error);
      state.completion = {};
      Py_CLEAR(state.frame_error);
    }
  }
  return true;
}
} // namespace

bool BPY_task_window_loop_owned() {
  return BLI_thread_is_main() && (busy || bool(active) || bool(pending));
}

bool BPY_task_window_loop_cancel() {
  if (!BLI_thread_is_main() || starting) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Window cancellation requires Main outside start");
    return false;
  }
  if (pending) {
    pending.reset();
    return true;
  }
  return !active || active->owner->request_cancel();
}

bool BPY_task_window_loop_schedule(
    std::unique_ptr<BPYTaskWindowRequest> &request) {
  if (!BLI_thread_is_main() || !request || pending || starting || active ||
      busy || BPY_task_main_frame_busy() || BPY_task_host_active() ||
      BPY_task_batch_active() ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Window start requires idle Main and one owned request");
    return false;
  }
  pending_epoch = BKE_mixar_task_access_registry().snapshot().epoch;
  pending = std::move(request);
  return true;
}

bool BPY_task_window_loop_submit(std::unique_ptr<BPYTaskLifecycle> &owner,
                                 const BPYTaskWindowCompletion &completion,
                                 const std::shared_ptr<void> &keepalive) {
  if (!BLI_thread_is_main() ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Window submission requires Main without pins");
    return false;
  }
  if (active || busy || pending || BPY_task_main_frame_busy() || !owner ||
      !completion || !owner->snapshot().started || owner->snapshot().closed) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Window submission requires one started native owner outside frames");
    return false;
  }
  try {
    auto state = std::make_unique<State>();
    state->completion = completion;
    state->keepalive = keepalive;
    state->owner = std::move(owner);
    active = std::move(state);
    return true;
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
    return false;
  }
}

BPYTaskWindowStep
BPY_task_window_loop_step(bContext *C, const std::function<void()> &frame) {
  BPYTaskWindowStep result;
  if (!BLI_thread_is_main()) {
    result.handled = result.failed = true;
    return result;
  }
  if (starting || busy) {
    result.handled = result.failed = true;
    return result;
  }
  if (pending) {
    result.handled = true;
    if (!C || !frame || BPY_task_main_frame_busy() ||
        BPY_task_main_legacy_active() ||
        BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
      result.failed = true;
      return result; // Keep the request until its outer Main boundary.
    }
    Attachment attachment;
    if (BKE_mixar_task_access_registry().snapshot().epoch == pending_epoch &&
        !pending->ready()) {
      Busy guard;
      try {
        frame(); // No worker/host exists yet; native job cleanup must progress.
        result.frame_ran = true;
      } catch (...) {
        PyErr_SetString(PyExc_RuntimeError, "Pending window frame threw");
      }
      if (PyErr_Occurred()) {
        PyObject *error = PyErr_GetRaisedException();
        PyErr_DisplayException(error);
        Py_XDECREF(error);
        pending.reset();
        result.failed = result.completed = true;
      }
      return result;
    }
    auto request = std::move(pending);
    starting = true;
    bool ok = false;
    try {
      if (BKE_mixar_task_access_registry().snapshot().epoch != pending_epoch) {
        PyErr_SetString(PyExc_ReferenceError,
                        "Queued window start belongs to a replaced scene");
      } else {
        // Context cleanup precedes launch. Subsequent frames own their own
        // drained context intervals; no outer context spans worker execution.
        {
          Context context(C);
        }
        if (!PyErr_Occurred()) {
          ok = request->start(C);
        }
      }
    } catch (...) {
      PyErr_SetString(PyExc_RuntimeError, "Queued window start threw");
    }
    if (!ok || !active || PyErr_Occurred()) {
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_RuntimeError,
                        "Queued window start did not submit a batch");
      }
      result.failed = true;
      if (active) {
        capture_failure(*active);
        active->owner->request_cancel();
        PyErr_Clear();
      } else {
        PyObject *error = PyErr_GetRaisedException();
        PyErr_DisplayException(error);
        Py_XDECREF(error);
        result.completed = true;
      }
    }
    request.reset(); // Native values only; nested admission remains closed.
    starting = false;
    return result;
  }
  if (!active && !busy) {
    return result;
  }
  result.handled = true;
  if (busy || !C || !frame ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    result.failed = true;
    return result;
  }
  Busy guard;
  Attachment attachment; // No bpy_context_set before native access is drained.
  auto &state = *active;
  if (state.frame_error && !state.owner->request_cancel()) {
    capture_failure(state);
  }
  BPYTaskLifecycle::Tick tick = BPYTaskLifecycle::Tick::Error;
  try {
    tick = state.owner->tick([&] {
      Context context(
          C); // Context refresh AND cleanup remain inside the frame.
      result.frame_ran = true;
      frame();
    });
  } catch (...) {
    PyErr_SetString(PyExc_RuntimeError, "Parallel window frame threw");
  }
  if (tick == BPYTaskLifecycle::Tick::Error || PyErr_Occurred()) {
    capture_failure(state);
    state.owner->request_cancel();
    PyErr_Clear();
  }
  if (!state.owner->snapshot().finished) {
    return result;
  }
  complete(state, C);
  if (!state.owner->close()) {
    capture_failure(state);
    return result; // Never repeat completion or abandon retained ownership.
  }
  const auto exit = state.owner->take_exit();
  const auto continuation = state.owner->take_continuation();
  auto action = state.owner->take_action();
  result.completed = true;
  result.failed = state.failed;
  if (state.persisted) {
    result.exit_code = exit;
    result.continuation = continuation;
    result.action = std::move(action);
  }
  active.reset(); // Still attached and busy; admission cannot reenter cleanup.
  return result;
}

void BPY_task_window_loop_shutdown(bContext *C) {
  if (!BLI_thread_is_main() || starting) {
    return;
  }
  pending.reset(); // Unstarted native values need no Python or scene access.
  if (!active) {
    return;
  }
  const bool foreign_frame =
      BPY_task_main_frame_busy() && !active->owner->snapshot().pending_frame;
  BLI_assert(C && !busy && !foreign_frame &&
             !BKE_mixar_task_lifetime_domain().current_thread_pinned());
  if (!C || busy || foreign_frame ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    return;
  }
  Attachment attachment;
  while (active) {
    active->owner->request_cancel();
    BPY_task_window_loop_step(C, [] {});
    if (active) {
      Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(
          std::chrono::milliseconds(1));
      Py_END_ALLOW_THREADS
    }
  }
}
