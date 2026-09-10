/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_scheduler.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "bpy_task_admission.hh"
#include <new>
#include <utility>

namespace {
bool main_entry() {
  if (!BLI_thread_is_main() ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Script scheduler requires Main without pins");
    return false;
  }
  return true;
}
} // namespace

BPYTaskScriptScheduler::BPYTaskScriptScheduler(
    std::unique_ptr<BPYTaskScriptSession> session)
    : session_(std::move(session)), frame_(std::in_place) {}

BPYTaskScriptScheduler::~BPYTaskScriptScheduler() {
  BLI_assert(BLI_thread_is_main() && !ticking_);
  PyObject *saved = PyErr_GetRaisedException();
  // A retained frame barrier must be dropped BEFORE the session's emergency
  // cancel/drain/join path, which may need Main dispatch to progress.
  frame_.reset();
  session_.reset();
  Py_XDECREF(result_);
  Py_XDECREF(error_);
  PyErr_SetRaisedException(saved);
}

std::unique_ptr<BPYTaskScriptScheduler>
BPYTaskScriptScheduler::start(const std::vector<BPYTaskScript> &scripts,
                              const BPYTaskScriptPolicy &policy) {
  if (!main_entry()) {
    return nullptr;
  }
  if (!BPY_task_host_active() || BPY_task_main_frame_busy()) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Script scheduler requires an owned host outside Main frames");
    return nullptr;
  }
  auto session = BPYTaskScriptSession::start(scripts, policy);
  if (!session) {
    return nullptr;
  }
  try {
    return std::unique_ptr<BPYTaskScriptScheduler>(
        new BPYTaskScriptScheduler(std::move(session)));
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
    return nullptr;
  }
}

bool BPYTaskScriptScheduler::request_cancel() {
  if (!main_entry()) {
    return false;
  }
  if (!session_->finished()) {
    cancel_requested_ = true;
  }
  return true;
}

BPYTaskScriptScheduler::Tick BPYTaskScriptScheduler::finalize() {
  frame_.reset();
  PyObject *value = session_->finish();
  if (!session_->finished()) {
    Py_XDECREF(value);
    return Tick::Error;
  }
  ++finalizations_;
  result_ = value;
  if (!result_) {
    error_ = PyErr_GetRaisedException();
  }
  cancel_requested_ = false;
  return Tick::Finished;
}

BPYTaskScriptScheduler::Tick
BPYTaskScriptScheduler::tick(const std::function<void()> &frame_action) {
  if (!main_entry()) {
    return Tick::Error;
  }
  if (ticking_ ||
      (BPY_task_main_frame_busy() && !(frame_ && frame_->pending()))) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Script scheduler tick is outside running frames");
    return Tick::Error;
  }
  struct TickScope {
    bool &flag;
    ~TickScope() { flag = false; }
  } scope{ticking_};
  ticking_ = true;
  ++ticks_;
  if (session_->finished()) {
    return Tick::Finished;
  }
  if (cancel_requested_) {
    frame_.reset();
    frame_.emplace();
    session_->cancel();
    cancel_requested_ = false;
    if (PyErr_Occurred()) {
      return Tick::Error;
    }
    session_->poll();
    if (PyErr_Occurred()) {
      return Tick::Error;
    }
    // Give Main a complete boundary with no new frame before trying again.
    return session_->ready() ? finalize() : Tick::Control;
  }
  if (session_->ready()) {
    return finalize();
  }
  if (!frame_->pending()) {
    session_->poll();
    if (PyErr_Occurred()) {
      return Tick::Error;
    }
    if (session_->ready()) {
      return finalize();
    }
  }
  const bool ran = frame_->poll([&] {
    if (!session_->publish_frame()) {
      return;
    }
    ++frames_;
    frame_action();
  });
  return PyErr_Occurred() ? Tick::Error : ran ? Tick::Frame : Tick::Waiting;
}

PyObject *BPYTaskScriptScheduler::result() {
  if (!main_entry()) {
    return nullptr;
  }
  if (ticking_ || BPY_task_main_frame_busy() || !session_->finished()) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Scheduler result requires finished workers outside frames");
    return nullptr;
  }
  if (error_) {
    PyErr_SetRaisedException(Py_NewRef(error_));
    return nullptr;
  }
  return Py_XNewRef(result_);
}

BPYTaskScriptScheduler::Snapshot BPYTaskScriptScheduler::snapshot() const {
  BLI_assert(BLI_thread_is_main());
  return {ticks_,
          frames_,
          finalizations_,
          frame_ && frame_->pending(),
          cancel_requested_,
          session_->finished()};
}
