/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_main_dispatch_probe.hh"
#include "../bpy_task_admission.hh"
#include "../bpy_task_main_dispatch.hh"
#include "../bpy_task_main_frame.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "mixar_task_main_frame_probe.hh"

#include <atomic>
#include <chrono>
#include <stdexcept>
#include <thread>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
using blender::mixar::parallel::NativeHandle;
struct ReleaseCheck {
  BPYTaskMainDispatcher *dispatcher;
  bool released = false;
  bool valid = false;
};
void release_marker(PyObject *capsule) {
  auto *check = static_cast<ReleaseCheck *>(
      PyCapsule_GetPointer(capsule, "Mixar.DispatchProbe"));
  check->valid = PyThreadState_GetUnchecked() &&
                 check->dispatcher->snapshot().pending == 0 &&
                 BLI_thread_is_main();
  check->released = true;
}

bool expect_pending_timeout(NativeHandle owner, uint64_t epoch) {
  BPYTaskMainDispatcher dispatcher;
  ReleaseCheck released{&dispatcher};
  PyObject *marker =
      PyCapsule_New(&released, "Mixar.DispatchProbe", release_marker);
  if (!marker) {
    return false;
  }
  std::atomic<bool> done = false;
  bool correct = false;
  int called = 0;
  std::thread worker([&] {
    const auto gil = PyGILState_Ensure();
    PyObject *result = dispatcher.invoke(
        epoch, owner,
        [&] {
          ++called;
          return Py_NewRef(marker);
        },
        {marker}, Clock::now() + 25ms);
    correct = !result && PyErr_ExceptionMatches(PyExc_TimeoutError);
    Py_XDECREF(result);
    PyErr_Clear();
    PyGILState_Release(gil);
    done = true;
  });
  Py_BEGIN_ALLOW_THREADS while (!done && dispatcher.snapshot().pending == 0) {
    dispatcher.wait_for_activity(2ms);
  }
  Py_END_ALLOW_THREADS Py_DECREF(
      marker); // Only the queued request now owns the marker.
  Py_BEGIN_ALLOW_THREADS worker.join();
  Py_END_ALLOW_THREADS const bool retained = !released.released;
  dispatcher
      .pump(); // Release may reenter snapshot(); no metadata lock may be held.
  dispatcher.close();
  return correct && retained && released.released && released.valid &&
         called == 0;
}

bool poll_while_native_work_runs(NativeHandle owner, uint64_t epoch,
                                 int which) {
  using namespace blender::mixar::parallel;
  auto &registry = BKE_mixar_task_access_registry();
  int published = 0;
  BPYTaskMainDispatcher dispatcher(64, [&] {
    ++published;
    return BLI_thread_is_main() && BPY_task_main_access_active() &&
           registry.snapshot().barrier &&
           !BKE_mixar_task_lifetime_domain().current_thread_pinned();
  });
  std::atomic<bool> acquired = false, release = false, holder_done = false;
  bool watchdog = false;
  std::thread holder([&] {
    {
      NativeAccess access(registry, epoch,
                          {{owner.resource, AccessMode::Read}});
      acquired = bool(access);
      const auto deadline = Clock::now() + 3s;
      while (access && !release && Clock::now() < deadline) {
        std::this_thread::yield();
      }
      watchdog = !release;
    }
    holder_done = true;
  });
  Py_BEGIN_ALLOW_THREADS while (!acquired && !holder_done) {
    std::this_thread::yield();
  }
  Py_END_ALLOW_THREADS std::atomic<bool> cancelled = false, done = false;
  bool correct = false;
  int called = 0;
  std::thread worker([&] {
    const auto gil = PyGILState_Ensure();
    PyObject *result = dispatcher.invoke(
        epoch, owner,
        [&]() -> PyObject * {
          ++called;
          // Reentrant polling must not steal this action's barrier.
          if (published != 1 || dispatcher.poll() || !registry.snapshot().barrier ||
              !BLI_thread_is_main() || !BPY_task_main_access_active()) {
            PyErr_SetString(PyExc_AssertionError,
                            "Invalid polled action ownership");
            return nullptr;
          }
          return PyLong_FromLong(456);
        },
        {}, Clock::now() + 5s, &cancelled);
    correct = which == 0 ? result && PyLong_AsLong(result) == 456
                         : !result && PyErr_ExceptionMatches(
                                          which == 1 ? PyExc_InterruptedError
                                                     : PyExc_RuntimeError);
    Py_XDECREF(result);
    PyErr_Clear();
    PyGILState_Release(gil);
    done = true;
    dispatcher.wake();
  });
  Py_BEGIN_ALLOW_THREADS while (!done && dispatcher.snapshot().pending == 0) {
    dispatcher.wait_for_activity(2ms);
  }
  Py_END_ALLOW_THREADS
      // The holder releases ONLY after Main gets control back. A blocking poll
      // would trip the holder's watchdog, so no wall-time performance threshold
      // is needed to establish nonblocking behavior.
      bool valid = acquired && !dispatcher.poll() && !holder_done && !done &&
                   called == 0 && published == 0 && registry.snapshot().barrier;
  valid &= !dispatcher.poll() && registry.snapshot().barrier;
  BPYTaskMainFrame competing_frame;
  valid &= !competing_frame.poll([] {}) && !BPY_task_main_frame_busy();
  if (which == 1) {
    cancelled = true;
    valid &= dispatcher.poll() && !registry.snapshot().barrier;
  } else if (which == 2) {
    dispatcher.close();
    valid &= !registry.snapshot().barrier;
  }
  release = true;
  Py_BEGIN_ALLOW_THREADS holder.join();
  Py_END_ALLOW_THREADS while (!done) {
    dispatcher.poll();
    Py_BEGIN_ALLOW_THREADS dispatcher.wait_for_activity(2ms);
    Py_END_ALLOW_THREADS
  }
  Py_BEGIN_ALLOW_THREADS worker.join();
  Py_END_ALLOW_THREADS dispatcher.close();
  return valid && !watchdog && correct && called == (which == 0 ? 1 : 0) &&
         published == (which == 0 ? 1 : 0) &&
         !registry.snapshot().barrier && dispatcher.snapshot().pending == 0;
}

bool run_case(NativeHandle owner, uint64_t epoch, int which) {
  /* A diagnostic-only owner lets us test revocation without retiring the
   * fixture's live Mesh. It must remain allocated until its handle is gone. */
  int temporary_owner = 0;
  auto &registry = BKE_mixar_task_access_registry();
  if (which == 7 || which == 11) {
    owner = registry.publish(&temporary_owner, 1);
    if (!owner) {
      return false;
    }
  }
  int published = 0;
  BPYTaskMainDispatcher dispatcher(which == 4 ? 0 : 8, [&] {
    ++published;
    if (!BLI_thread_is_main() || !BPY_task_main_access_active() ||
        !registry.snapshot().barrier ||
        BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
      PyErr_SetString(PyExc_AssertionError, "Publication ran outside the native barrier");
      return false;
    }
    if (which == 8) {
      PyErr_SetString(PyExc_ValueError, "publication failure");
      return false;
    }
    if (which == 9) { return false; }
    if (which == 10) { throw std::runtime_error("publication exception"); }
    if (which == 11) { return registry.retire(&temporary_owner, 1); }
    return true;
  });
  if (which == 5) {
    dispatcher.close();
  }
  std::atomic<bool> cancelled = which == 0;
  std::atomic<bool> done = false;
  bool correct = false;
  int called = 0;
  std::thread worker([&] {
    const auto gil = PyGILState_Ensure();
    PyObject *result = dispatcher.invoke(
        epoch + (which == 3), owner,
        [&]() -> PyObject * {
          ++called;
          if (published != 1 || !BLI_thread_is_main() || !BPY_task_main_access_active() ||
              BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
            PyErr_SetString(
                PyExc_AssertionError,
                "Dispatch action has wrong thread or retained pins");
            return nullptr;
          }
          if (which == 1) {
            PyErr_SetString(PyExc_KeyError, "main-thread-error");
            return nullptr;
          }
          cancelled = true;
          Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(25ms);
          Py_END_ALLOW_THREADS if (done.load()) {
            PyErr_SetString(PyExc_AssertionError,
                            "Running dispatch returned before completion");
            return nullptr;
          }
          return PyLong_FromLong(123);
        },
        {}, Clock::now() + 2s, &cancelled);
    if (which == 2) {
      correct = result && PyLong_AsLong(result) == 123;
    } else {
      PyObject *expected = which == 0                   ? PyExc_InterruptedError
                           : which == 1                 ? PyExc_KeyError
                           : (which == 3 || which == 7 || which == 11) ? PyExc_ReferenceError
                           : which == 8                 ? PyExc_ValueError
                                                        : PyExc_RuntimeError;
      correct = !result && PyErr_ExceptionMatches(expected);
    }
    Py_XDECREF(result);
    PyErr_Clear();
    PyGILState_Release(gil);
    done = true;
    dispatcher.wake();
  });
  bool pending_verified = true;
  if (which == 6 || which == 7) {
    /* Deliberately hold Main off until the request is queued. Closing an
     * already closed dispatcher does not exercise waking a queued caller. */
    Py_BEGIN_ALLOW_THREADS while (!done && dispatcher.snapshot().pending == 0) {
      dispatcher.wait_for_activity(2ms);
    }
    Py_END_ALLOW_THREADS pending_verified = dispatcher.snapshot().pending == 1;
    if (which == 6) {
      dispatcher.close();
    } else {
      pending_verified &= registry.retire(&temporary_owner, 1);
    }
  }
  while (!done) {
    dispatcher.pump();
    Py_BEGIN_ALLOW_THREADS dispatcher.wait_for_activity(2ms);
    Py_END_ALLOW_THREADS
  }
  Py_BEGIN_ALLOW_THREADS worker.join();
  Py_END_ALLOW_THREADS dispatcher.close();
  return pending_verified && correct &&
         published == ((which == 1 || which == 2 || which >= 8) ? 1 : 0) &&
         dispatcher.snapshot().executed == ((which == 1 || which == 2) ? 1 : 0) &&
         called == ((which == 1 || which == 2) ? 1 : 0);
}
} // namespace

bool BPY_task_main_dispatch_probe(NativeHandle owner, uint64_t epoch) {
  if (!BPY_task_main_frame_probe(owner, epoch)) {
    return false;
  }
  for (int which = 0; which < 3; ++which) {
    if (!poll_while_native_work_runs(owner, epoch, which) ||
        BPY_task_main_access_active()) {
      PyErr_Format(PyExc_AssertionError,
                   "Main dispatch polling check %d failed", which);
      return false;
    }
  }
  if (!expect_pending_timeout(owner, epoch)) {
    PyErr_SetString(PyExc_AssertionError,
                    "Main dispatch timeout/reference ownership check failed");
    return false;
  }
  for (int which = 0; which < 12; ++which) {
    if (!run_case(owner, epoch, which) || BPY_task_main_access_active()) {
      PyErr_Format(PyExc_AssertionError, "Main dispatch fault check %d failed",
                   which);
      return false;
    }
  }
  return true;
}
