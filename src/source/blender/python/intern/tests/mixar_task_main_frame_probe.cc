/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_main_frame_probe.hh"
#include "../bpy_task_admission.hh"
#include "../bpy_task_main_frame.hh"
#include "BKE_mixar_task_lifetime.hh"
#include <Python.h>
#include <atomic>
#include <chrono>
#include <stdexcept>
#include <thread>

namespace {
using namespace blender::mixar::parallel;
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
bool one_case(NativeHandle handle, uint64_t epoch, int which) {
  auto &registry = BKE_mixar_task_access_registry();
  BPYTaskMainFrame frame, other;
  std::atomic<bool> held = false, release = false, done = false;
  bool timed_out = false;
  std::thread worker([&] {
    {
      NativeAccess access(registry, epoch,
                          {{handle.resource, AccessMode::Read}});
      held = bool(access);
      auto deadline = Clock::now() + 3s;
      while (access && !release && Clock::now() < deadline) {
        std::this_thread::yield();
      }
      timed_out = !release;
    }
    done = true;
  });
  Py_BEGIN_ALLOW_THREADS while (!held && !done) { std::this_thread::yield(); }
  Py_END_ALLOW_THREADS int called = 0;
  bool valid = true;
  auto action = [&] {
    ++called;
    valid &= BPY_task_main_access_active() && BPY_task_main_frame_busy() &&
             registry.snapshot().barrier &&
             registry.snapshot().active_tasks == 0;
    valid &= !frame.close() && !frame.poll([] {}) && !other.poll([] {});
    valid &= other.close() && BPY_task_main_frame_busy();
    NativeAccess excluded(registry, epoch,
                          {{handle.resource, AccessMode::Read}});
    valid &= !excluded;
    if (which == 1) {
      throw std::runtime_error("frame callback failure");
    }
    if (which == 2) {
      PyErr_SetString(PyExc_KeyError, "frame Python failure");
    }
  };
  // The native holder can only be released after Main regains control.
  valid &= held && !frame.poll(action) && called == 0 && !done &&
           BPY_task_main_frame_busy() && !BPY_task_main_access_active();
  valid &= !other.poll([] {}) && !frame.poll(action);
  if (which == 3) {
    valid &= frame.close() && !BPY_task_main_frame_busy() &&
             !registry.snapshot().barrier && !frame.poll(action);
  }
  release = true;
  Py_BEGIN_ALLOW_THREADS worker.join();
  Py_END_ALLOW_THREADS if (which != 3) {
    bool threw = false;
    try {
      valid &= frame.poll(action);
    } catch (const std::runtime_error &) {
      threw = true;
    }
    valid &= threw == (which == 1);
    valid &= bool(PyErr_ExceptionMatches(PyExc_KeyError)) == (which == 2);
    PyErr_Clear();
    valid &= called == 1 && !BPY_task_main_frame_busy() &&
             !BPY_task_main_access_active() && !registry.snapshot().barrier;
    valid &= frame.poll([&] { ++called; }) && called == 2;
  }
  valid &= frame.close() && !timed_out && !BPY_task_main_frame_busy() &&
           !BPY_task_main_access_active() && !registry.snapshot().barrier;
  NativeAccess recovered(registry, epoch,
                         {{handle.resource, AccessMode::Read}});
  return valid && bool(recovered);
}
} // namespace

bool BPY_task_main_frame_probe(NativeHandle owner, uint64_t epoch) {
  for (int which = 0; which < 4; ++which) {
    if (!one_case(owner, epoch, which)) {
      PyErr_Format(PyExc_AssertionError, "Main frame ownership case %d failed",
                   which);
      return false;
    }
  }
  return true;
}
