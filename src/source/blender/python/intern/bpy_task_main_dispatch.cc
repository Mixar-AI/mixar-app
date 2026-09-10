/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_task_main_dispatch.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "bpy_task_admission.hh"

#include <condition_variable>
#include <deque>
#include <mutex>
#include <new>
#include <utility>
#include <vector>

namespace {
using namespace blender::mixar::parallel;
using Clock = std::chrono::steady_clock;
enum class Status { Queued, Running, Done, Cancelled, TimedOut, Closed };
struct Request {
  std::mutex mutex;
  std::condition_variable changed;
  Status status = Status::Queued;
  uint64_t epoch;
  NativeHandle owner;
  Clock::time_point deadline;
  const std::atomic<bool> *cancelled;
  std::function<PyObject *()> action;
  std::vector<PyObject *> refs;
  PyObject *result = nullptr;
  PyObject *error = nullptr;
  ~Request() {
    /* Last references are always released attached, outside metadata locks. */
    PyObject *saved_error = PyErr_GetRaisedException();
    Py_XDECREF(result);
    Py_XDECREF(error);
    for (PyObject *object : refs) {
      Py_DECREF(object);
    }
    PyErr_SetRaisedException(saved_error);
  }
  void withdraw_if_needed() {
    if (status != Status::Queued) {
      return;
    }
    if (cancelled && cancelled->load()) {
      status = Status::Cancelled;
    } else if (Clock::now() >= deadline) {
      status = Status::TimedOut;
    }
    if (status != Status::Queued) {
      changed.notify_all();
    }
  }
};
} // namespace

struct BPYTaskMainDispatcher::State {
  std::mutex mutex;
  std::condition_variable changed;
  std::deque<std::shared_ptr<Request>> queue;
  size_t capacity;
  uint64_t revision = 0, executed = 0, withdrawn = 0;
  bool closed = false;
  // Main-only ownership. Do not place a Python callback/destructor under the
  // queue mutex, or let a reentrant poll reuse a running action's barrier.
  AccessBarrier draining;
  std::function<bool()> before_action;
  State(size_t capacity, std::function<bool()> before_action)
      : capacity(capacity), before_action(std::move(before_action)) {}
};

BPYTaskMainDispatcher::BPYTaskMainDispatcher(size_t capacity,
                                           std::function<bool()> before_action)
    : state_(std::make_shared<State>(capacity, std::move(before_action))) {}
BPYTaskMainDispatcher::~BPYTaskMainDispatcher() { close(); }

PyObject *BPYTaskMainDispatcher::invoke(
    uint64_t epoch, NativeHandle owner, std::function<PyObject *()> action,
    std::initializer_list<PyObject *> keepalive, Clock::time_point deadline,
    const std::atomic<bool> *cancelled) {
  if (BLI_thread_is_main() ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Main dispatch requires an unpinned worker thread");
    return nullptr;
  }
  std::shared_ptr<Request> request;
  bool queued = false;
  try {
    request = std::make_shared<Request>();
    request->epoch = epoch;
    request->owner = owner;
    request->deadline = deadline;
    request->cancelled = cancelled;
    request->action = std::move(action);
    request->refs.reserve(keepalive.size());
    for (PyObject *object : keepalive) {
      if (object) {
        request->refs.push_back(Py_NewRef(object));
      }
    }
    {
      std::lock_guard lock(state_->mutex);
      if (!state_->closed && state_->queue.size() < state_->capacity) {
        state_->queue.push_back(request);
        ++state_->revision;
        state_->changed.notify_all();
        queued = true;
      }
    }
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
  if (!queued) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Main dispatch queue is closed or full");
    return nullptr;
  }
  Status status;
  PyObject *result = nullptr, *error = nullptr;
  Py_BEGIN_ALLOW_THREADS {
    std::unique_lock lock(request->mutex);
    while (request->status == Status::Queued ||
           request->status == Status::Running) {
      request->withdraw_if_needed();
      if (request->status != Status::Queued &&
          request->status != Status::Running) {
        break;
      }
      /* Running work cannot be withdrawn or replayed after a deadline. */
      request->changed.wait_for(lock, std::chrono::milliseconds(10));
    }
    status = request->status;
    result = std::exchange(request->result, nullptr);
    error = std::exchange(request->error, nullptr);
  }
  Py_END_ALLOW_THREADS if (error) {
    PyErr_SetRaisedException(error);
    return nullptr;
  }
  if (status == Status::Done) {
    return result;
  }
  PyErr_SetString(
      status == Status::TimedOut    ? PyExc_TimeoutError
      : status == Status::Cancelled ? PyExc_InterruptedError
                                    : PyExc_RuntimeError,
      status == Status::TimedOut    ? "Main dispatch timed out before execution"
      : status == Status::Cancelled ? "Main dispatch cancelled before execution"
                                    : "Main dispatch closed before execution");
  return nullptr;
}

bool BPYTaskMainDispatcher::poll() {
  BLI_assert(BLI_thread_is_main());
  BLI_assert(!BKE_mixar_task_lifetime_domain().current_thread_pinned());
  std::shared_ptr<Request> request;
  {
    std::lock_guard lock(state_->mutex);
    if (state_->queue.empty()) {
      return false;
    }
    request = state_->queue.front();
  }
  auto &registry = BKE_mixar_task_access_registry();
  bool execute = false;
  {
    std::lock_guard lock(request->mutex);
    request->withdraw_if_needed();
    if (request->status == Status::Queued) {
      if (!state_->draining) {
        state_->draining = registry.request_barrier();
      }
      if (!state_->draining.ready()) {
        return false;
      }
      request->status = Status::Running;
      execute = true;
    }
  }
  // Keep exclusive ownership through the callback, but hide it from a nested
  // poll. A nested request cannot obtain another registry barrier.
  auto barrier = std::move(state_->draining);
  {
    std::lock_guard lock(state_->mutex);
    state_->queue.pop_front();
    if (!execute) {
      ++state_->withdrawn;
    }
  }
  if (!execute) {
    return true;
  }
  PyObject *result = nullptr;
  if (registry.snapshot().epoch != request->epoch ||
      !registry.contains_handle(request->owner)) {
    PyErr_SetString(PyExc_ReferenceError,
                    "Main dispatch owner or scene epoch expired");
  } else {
    try {
      // The local barrier is ready and remains alive through this callback.
      BPYTaskMainAccessScope access;
      const bool published = !state_->before_action || state_->before_action();
      if (!published || PyErr_Occurred()) {
        if (!PyErr_Occurred()) {
          PyErr_SetString(PyExc_RuntimeError,
                          "Main dispatch publication failed before action");
        }
      } else if (registry.snapshot().epoch != request->epoch ||
                 !registry.contains_handle(request->owner)) {
        // Publication can run native callbacks. Revalidate after it as well.
        PyErr_SetString(PyExc_ReferenceError,
                        "Main dispatch owner expired during publication");
      } else {
        {
          std::lock_guard lock(state_->mutex);
          ++state_->executed;
        }
        result = request->action();
      }
    } catch (...) {
      PyErr_SetString(PyExc_RuntimeError, "Main dispatch action failed");
    }
  }
  if (!result && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Main dispatch action returned no result");
  }
  PyObject *error = result ? nullptr : PyErr_GetRaisedException();
  {
    std::lock_guard lock(request->mutex);
    request->result = result;
    request->error = error;
    request->status = Status::Done;
    request->changed.notify_all();
  }
  return true;
}

bool BPYTaskMainDispatcher::pump() {
  auto &registry = BKE_mixar_task_access_registry();
  while (true) {
    const uint64_t token = registry.change_token();
    if (poll()) {
      return true;
    }
    if (!state_->draining) {
      return false;
    }
    Py_BEGIN_ALLOW_THREADS registry.wait_for_change(
        token, Clock::now() + std::chrono::milliseconds(10));
    Py_END_ALLOW_THREADS
  }
}

void BPYTaskMainDispatcher::close() {
  BLI_assert(BLI_thread_is_main());
  std::deque<std::shared_ptr<Request>> pending;
  {
    std::lock_guard lock(state_->mutex);
    state_->closed = true;
    pending.swap(state_->queue);
    ++state_->revision;
    state_->changed.notify_all();
  }
  state_->draining = {};
  for (auto &request : pending) {
    std::lock_guard lock(request->mutex);
    if (request->status == Status::Queued) {
      request->status = Status::Closed;
      request->changed.notify_all();
    }
  }
}
void BPYTaskMainDispatcher::wake() {
  std::lock_guard lock(state_->mutex);
  ++state_->revision;
  state_->changed.notify_all();
}
void BPYTaskMainDispatcher::wait_for_activity(
    std::chrono::milliseconds duration) {
  std::unique_lock lock(state_->mutex);
  const uint64_t revision = state_->revision;
  state_->changed.wait_for(lock, duration, [&] {
    return state_->closed || !state_->queue.empty() ||
           state_->revision != revision;
  });
}
BPYTaskMainDispatcher::Snapshot BPYTaskMainDispatcher::snapshot() const {
  std::lock_guard lock(state_->mutex);
  return {state_->queue.size(), state_->executed, state_->withdrawn,
          state_->closed};
}
