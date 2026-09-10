/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_lifecycle.hh"
#include "../BPY_task_lifecycle.hh"
#include "../BPY_task_window_loop.hh"
#include "BKE_mixar_task_admission.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include <utility>

namespace {
// Main-only registry. The foreign-thread check must precede every read.
BPYTaskLifecycle *active = nullptr;
bool main_entry() {
  if (!BLI_thread_is_main() ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Script lifecycle requires Main without pins");
    return false;
  }
  return true;
}
struct Busy {
  bool &value;
  explicit Busy(bool &value) : value(value) { value = true; }
  ~Busy() { value = false; }
};
} // namespace

bool BPY_task_defer_exit(int exit_code) {
  if (!BLI_thread_is_main() || !active) {
    return false;
  }
  // May run inside a frame, preflight, persistence, or cleanup callback. Do
  // not touch the scheduler or Python here: its next tick owns cancellation.
  if (!active->exit_code_ && !active->continuation_ && !active->action_) {
    active->exit_code_ = exit_code;
  }
  return true;
}

bool BPY_task_defer_continuation(BPYTaskContinuation continuation) {
  if (!BLI_thread_is_main() || !active) {
    return false;
  }
  BLI_assert(continuation);
  if (!active->exit_code_ && !active->continuation_ && !active->action_) {
    active->continuation_ = continuation;
  }
  return true;
}

bool BPY_task_lifecycle_active() { return BLI_thread_is_main() && active; }

bool BPY_task_transition_capture_allowed() {
  return BLI_thread_is_main() &&
         !BKE_mixar_task_lifetime_domain().current_thread_pinned() &&
         (!BPY_task_batch_active() || BPY_task_main_access_active());
}

bool BPY_task_transition_blocked() {
  return !BLI_thread_is_main() || active || BPY_task_batch_active() ||
         BPY_task_main_frame_busy() || BPY_task_window_loop_owned() ||
         BKE_mixar_task_admission().transition_active() ||
         BKE_mixar_task_lifetime_domain().current_thread_pinned();
}

bool BPY_task_defer_action(std::unique_ptr<BPYTaskNativeAction> &action) {
  if (!BLI_thread_is_main() || !active || !action) {
    return false;
  }
  if (!active->exit_code_ && !active->continuation_ && !active->action_) {
    active->action_ = std::move(action);
  }
  return true;
}

BPYTaskLifecycle::BPYTaskLifecycle()
    : host_(std::make_unique<BPYTaskHostScope>()) {}

BPYTaskLifecycle::~BPYTaskLifecycle() {
  BLI_assert(BLI_thread_is_main() && !busy_);
  PyObject *saved = PyErr_GetRaisedException();
  busy_ = true;
  // Keep exit interception valid through all reference cleanup. Scheduler
  // destruction first drops its frame before emergency session drain/join.
  scheduler_.reset();
  host_.reset();
  if (active == this) {
    active = nullptr;
  }
  PyErr_SetRaisedException(saved);
}

std::unique_ptr<BPYTaskLifecycle> BPYTaskLifecycle::open() {
  if (!main_entry()) {
    return nullptr;
  }
  if (active || BPY_task_main_frame_busy()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Script lifecycle requires idle Main ownership");
    return nullptr;
  }
  try {
    auto owner = std::unique_ptr<BPYTaskLifecycle>(new BPYTaskLifecycle());
    if (!owner->host_->enter()) {
      return nullptr;
    }
    active = owner.get();
    return owner;
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
    return nullptr;
  }
}

bool BPYTaskLifecycle::entry(bool allow_pending_frame) {
  if (!main_entry()) {
    return false;
  }
  if (busy_ ||
      (BPY_task_main_frame_busy() && !(allow_pending_frame && scheduler_ &&
                                       scheduler_->snapshot().pending_frame))) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Script lifecycle control requires an outer scheduler boundary");
    return false;
  }
  return true;
}

bool BPYTaskLifecycle::start(const std::vector<BPYTaskScript> &scripts,
                             const BPYTaskScriptPolicy &policy) {
  if (!entry()) {
    return false;
  }
  if (closed_ || scheduler_ || exit_code_ || continuation_ || action_) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Script lifecycle cannot start another batch or start after exit");
    return false;
  }
  Busy guard(busy_);
  scheduler_ = BPYTaskScriptScheduler::start(scripts, policy);
  return bool(scheduler_);
}

BPYTaskLifecycle::Tick
BPYTaskLifecycle::tick(const std::function<void()> &frame_action) {
  if (!entry(true)) {
    return Tick::Error;
  }
  if (closed_ || !scheduler_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Script lifecycle has no running scheduler");
    return Tick::Error;
  }
  Busy guard(busy_);
  if (exit_code_ || continuation_ || action_) {
    // Reasserting the cancellation intent uses the scheduler's control-only
    // path each tick: it services at most one request and opens no new frame.
    if (!scheduler_->request_cancel()) {
      return Tick::Error;
    }
  }
  return scheduler_->tick(frame_action);
}

PyObject *BPYTaskLifecycle::result() {
  if (!entry()) {
    return nullptr;
  }
  if (closed_ || !scheduler_) {
    PyErr_SetString(PyExc_RuntimeError, "Script lifecycle has no outcome");
    return nullptr;
  }
  Busy guard(busy_);
  return scheduler_->result();
}

bool BPYTaskLifecycle::request_cancel() {
  if (!main_entry()) {
    return false;
  }
  if (closed_ || !scheduler_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Script lifecycle has no scheduler to cancel");
    return false;
  }
  return scheduler_->request_cancel();
}

bool BPYTaskLifecycle::visit_result(
    const std::function<bool(PyObject *, PyObject *)> &action) {
  if (!entry()) {
    return false;
  }
  if (closed_ || !scheduler_ || !scheduler_->snapshot().finished || !action) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Completion requires a finalized owned lifecycle");
    return false;
  }
  Busy guard(busy_);
  struct Outcome {
    PyObject *result, *error;
    ~Outcome() {
      PyObject *saved = PyErr_GetRaisedException();
      Py_XDECREF(result);
      Py_XDECREF(error);
      PyErr_SetRaisedException(saved);
    }
  } outcome{scheduler_->result(), nullptr};
  if (!outcome.result) {
    outcome.error = PyErr_GetRaisedException();
  }
  return action(outcome.result, outcome.error);
}

bool BPYTaskLifecycle::close() {
  if (!entry()) {
    return false;
  }
  if (closed_) {
    return true;
  }
  if (scheduler_ && !scheduler_->snapshot().finished) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Finalize script workers before closing their lifecycle");
    return false;
  }
  Busy guard(busy_);
  scheduler_.reset();
  host_.reset();
  active = nullptr;
  closed_ = true;
  return true;
}

std::optional<int> BPYTaskLifecycle::take_exit() {
  if (!entry()) {
    return std::nullopt;
  }
  if (!closed_) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Release script ownership before taking the exit continuation");
    return std::nullopt;
  }
  return std::exchange(exit_code_, std::nullopt);
}

BPYTaskLifecycle::Snapshot BPYTaskLifecycle::snapshot() const {
  BLI_assert(BLI_thread_is_main());
  return {bool(scheduler_),
          scheduler_ && scheduler_->snapshot().finished,
          closed_,
          bool(exit_code_),
          busy_,
          scheduler_ && scheduler_->snapshot().pending_frame,
          bool(continuation_),
          bool(action_)};
}

BPYTaskContinuation BPYTaskLifecycle::take_continuation() {
  if (!entry()) {
    return nullptr;
  }
  if (!closed_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Release script ownership before taking its continuation");
    return nullptr;
  }
  return std::exchange(continuation_, nullptr);
}

std::unique_ptr<BPYTaskNativeAction> BPYTaskLifecycle::take_action() {
  if (!entry()) {
    return nullptr;
  }
  if (!closed_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Release script ownership before taking its native action");
    return nullptr;
  }
  return std::move(action_);
}
