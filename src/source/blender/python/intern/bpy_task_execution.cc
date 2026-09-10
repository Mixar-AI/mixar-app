/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_execution.hh"
#include "BKE_mixar_task_lifetime.hh"
#include <frameobject.h>
#include <vector>

namespace {
thread_local BPYTaskExecutionScope *current = nullptr;
}

BPYTaskExecutionScope::BPYTaskExecutionScope(
    const std::atomic<bool> *cancelled,
    std::chrono::steady_clock::time_point deadline, PyObject *code)
    : cancelled_(cancelled), deadline_(deadline), code_(code) {}

bool BPYTaskExecutionScope::enter() {
  if (entered_ || BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Execution checks require an unpinned attached worker");
    return false;
  }
  if (!code_ || !PyCode_Check(code_)) {
    PyErr_SetString(PyExc_TypeError, "Execution checks require compiled source");
    return false;
  }
  try {
    std::vector<PyCodeObject *> pending{reinterpret_cast<PyCodeObject *>(code_)};
    while (!pending.empty()) {
      auto *code = pending.back();
      pending.pop_back();
      if (!source_codes_.insert(code).second) { continue; }
      // Compiled constants own every nested function/lambda/comprehension code
      // through task evaluation. Identity cannot be forged with a filename.
      for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(code->co_consts); ++i) {
        PyObject *item = PyTuple_GET_ITEM(code->co_consts, i);
        if (PyCode_Check(item)) { pending.push_back(reinterpret_cast<PyCodeObject *>(item)); }
      }
    }
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
    return false;
  }
  PyThreadState *state = PyThreadState_Get();
  previous_trace_ = state->c_tracefunc;
  previous_object_ = Py_XNewRef(state->c_traceobj);
  previous_scope_ = current;
  current = this;
  entered_ = true;
  PyEval_SetTrace(trace, Py_None);
  if (state->c_tracefunc != trace || state->c_traceobj != Py_None) {
    PyErr_SetString(PyExc_RuntimeError, "Could not install execution checks");
    return false;
  }
  return check(true) == 0;
}

void BPYTaskExecutionScope::raise_stop() {
  PyErr_SetString(stop_ == Stop::Cancelled ? PyExc_InterruptedError
                                           : PyExc_TimeoutError,
                  stop_ == Stop::Cancelled
                      ? "Script cancelled during Python execution"
                      : "Script deadline expired during Python execution");
}

int BPYTaskExecutionScope::check(bool force) {
  if (stop_ == Stop::None) {
    if (cancelled_ && cancelled_->load(std::memory_order_relaxed)) {
      stop_ = Stop::Cancelled;
    } else if ((force || events_ % 64 == 0) &&
               std::chrono::steady_clock::now() >= deadline_) {
      stop_ = Stop::Deadline;
    }
  }
  if (stop_ != Stop::None) {
    // CPython removes a failing trace. Public source admission therefore
    // rejects stop-catching handlers and permits only bounded finally cleanup.
    // Trusted internal diagnostics may still exercise the cooperative scope.
    if (PyThreadState_Get()->c_tracefunc == trace) {
      PyEval_SetTrace(nullptr, nullptr);
    }
    raise_stop();
    return -1;
  }
  return 0;
}

int BPYTaskExecutionScope::trace(PyObject *, PyFrameObject *frame, int event,
                                 PyObject *) {
  if (!current) {
    PyErr_SetString(PyExc_RuntimeError, "Execution scope is unavailable");
    return -1;
  }
  // Generator finalization emits CALL/EXCEPTION/RETURN events and CPython
  // ignores errors raised while closing it. Raising there would remove our
  // trace without unwinding the script. Admitted generators have no finally
  // bodies (Yield is not admitted); check executable lines instead. Entry and
  // finish still check scripts which execute no lines. Arbitrary finalizers
  // remain outside the public source contract.
  if (event != PyTrace_LINE) { return 0; }
  PyCodeObject *code = PyFrame_GetCode(frame);
  const bool submitted = current->source_codes_.find(code) != current->source_codes_.end();
  Py_DECREF(code);
  // Internal weakref/finalizer callbacks can swallow any injected exception,
  // including a LINE exception. Never deliver a stop into those code objects.
  // A returning helper reaches the next submitted line or the finish check;
  // a blocking native/helper call still needs its own cancellation protocol.
  if (!submitted) { return 0; }
  // No Python allocation or native lock on the successful fast path.
  ++current->events_;
  return current->check(false);
}

bool BPYTaskExecutionScope::finish() {
  if (stop_ != Stop::None) {
    // Cleanup errors cannot replace the attributed cancellation/deadline.
    raise_stop();
    return false;
  }
  if (PyErr_Occurred()) {
    return false;
  }
  return check(true) == 0;
}

BPYTaskExecutionScope::~BPYTaskExecutionScope() {
  if (!entered_) {
    return;
  }
  // Restoration happens before context/mesh teardown and preserves the actual
  // script error. No process-wide sys/threading trace function is installed.
  PyObject *error = PyErr_GetRaisedException();
  PyEval_SetTrace(previous_trace_, previous_object_);
  current = previous_scope_;
  Py_XDECREF(previous_object_);
  PyErr_SetRaisedException(error);
}
