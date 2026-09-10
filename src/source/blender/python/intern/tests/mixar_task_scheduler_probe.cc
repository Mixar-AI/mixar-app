/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_scheduler_probe.hh"
#include "../bpy_task_admission.hh"
#include "../bpy_task_scheduler.hh"
#include "BKE_mixar_task_lifetime.hh"
#include <condition_variable>
#include <mutex>
#include <stdexcept>
#include <thread>

namespace {
using Scheduler = BPYTaskScriptScheduler;
using Tick = Scheduler::Tick;
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;

// Native checkpoint holds actual mesh read leases. Python workers subsequently
// spin on atomic metadata so cancellation still reaches their tracing boundary.
struct Hold {
  blender::mixar::parallel::NativeHandle handle;
  uint64_t epoch;
  std::mutex mutex;
  std::condition_variable changed;
  int arrived = 0;
  bool released = false, watchdog = false;
  std::atomic<int> python_ready = 0;
  std::atomic<bool> proceed = false;
  explicit Hold(const BPYTaskScript &prototype)
      : handle(prototype.handle), epoch(prototype.epoch) {}
  static bool enter(void *data) {
    auto &self = *static_cast<Hold *>(data);
    using namespace blender::mixar::parallel;
    // The transfer checkpoint precedes the actual operation. Deliberately
    // retain a real read lease here to exercise the scheduler's drain path.
    NativeAccess access(BKE_mixar_task_access_registry(), self.epoch,
                        {{self.handle.resource, AccessMode::Read}});
    if (!access) {
      return false;
    }
    std::unique_lock lock(self.mutex);
    ++self.arrived;
    if (!self.changed.wait_for(lock, 5s, [&] { return self.released; })) {
      self.watchdog = true;
      return false;
    }
    return true;
  }
  bool all_arrived() {
    std::lock_guard lock(mutex);
    return arrived == 10;
  }
  void release() {
    std::lock_guard lock(mutex);
    released = true;
    changed.notify_all();
  }
};
PyObject *mark(PyObject *self, PyObject *) {
  auto *hold =
      static_cast<Hold *>(PyCapsule_GetPointer(self, "scheduler-hold"));
  if (!hold) {
    return nullptr;
  }
  ++hold->python_ready;
  Py_RETURN_NONE;
}
PyObject *proceed(PyObject *self, PyObject *) {
  auto *hold =
      static_cast<Hold *>(PyCapsule_GetPointer(self, "scheduler-hold"));
  return hold ? PyBool_FromLong(hold->proceed) : nullptr;
}
PyMethodDef mark_def = {"mark", mark, METH_NOARGS, nullptr};
PyMethodDef proceed_def = {"proceed", proceed, METH_NOARGS, nullptr};

std::unique_ptr<Scheduler> start(const BPYTaskScript &prototype, Hold &hold) {
  PyObject *capsule = PyCapsule_New(&hold, "scheduler-hold", nullptr);
  PyObject *marked = capsule ? PyCFunction_New(&mark_def, capsule) : nullptr;
  PyObject *proceeding =
      capsule ? PyCFunction_New(&proceed_def, capsule) : nullptr;
  std::vector<BPYTaskScript> scripts(10, prototype);
  std::vector<PyObject *> bindings;
  bool valid = marked && proceeding;
  for (int i = 0; valid && i < 10; ++i) {
    auto &script = scripts[i];
    script.bindings =
        Py_BuildValue("{s:O,s:O,s:O,s:i}", "mesh", prototype.mesh, "mark",
                      marked, "proceed", proceeding, "index", i);
    valid = script.bindings != nullptr;
    bindings.push_back(script.bindings);
    script.filename = "<scheduler-" + std::to_string(i) + ">";
    script.checkpoint = {Hold::enter, &hold};
    script.source = R"PY(
from array import array
values = array('f', [0]) * (len(mesh.vertices) * 3)
mesh.vertices.foreach_get('co', values)
mark()
while not proceed():
    pass
__result__ = index
)PY";
  }
  auto scheduler =
      valid ? Scheduler::start(scripts, {nullptr, Clock::now() + 20s})
            : nullptr;
  for (auto *value : bindings) {
    Py_XDECREF(value);
  }
  Py_XDECREF(proceeding);
  Py_XDECREF(marked);
  Py_XDECREF(capsule);
  return scheduler;
}
void yield() {
  Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
  Py_END_ALLOW_THREADS
}
bool denied(PyObject *value) {
  const bool valid = !value && PyErr_ExceptionMatches(PyExc_RuntimeError);
  Py_XDECREF(value);
  PyErr_Clear();
  return valid;
}
bool stage(bool valid, const char *label) {
  if (!valid && !PyErr_Occurred()) {
    PyErr_Format(PyExc_AssertionError, "Scheduler probe failed at %s", label);
  }
  return valid;
}
bool result_checks(Scheduler &scheduler, int mode) {
  PyObject *result = scheduler.result(), *again = scheduler.result();
  bool valid = result && result == again;
  if (result) {
    auto *rows = PyDict_GetItemString(result, "tasks");
    valid &= PyList_GET_SIZE(rows) == 10;
    for (int i = 0; i < 10; ++i) {
      auto *row = PyList_GET_ITEM(rows, i);
      auto *error = PyDict_GetItemString(row, "error");
      if (mode == 0 && error != Py_None && !PyErr_Occurred()) {
        PyErr_SetRaisedException(Py_NewRef(error));
      }
      valid &= mode == 0
                   ? error == Py_None &&
                         PyLong_AsLong(PyDict_GetItemString(row, "result")) == i
                   : PyErr_GivenExceptionMatches(error, PyExc_InterruptedError);
    }
  }
  Py_XDECREF(again);
  Py_XDECREF(result);
  return valid;
}

bool run(const BPYTaskScript &prototype, int mode) {
  BPYTaskHostScope host;
  if (!host.enter()) {
    return false;
  }
  // Borrowed data must survive scheduler destruction on EVERY path.
  Hold hold(prototype);
  auto scheduler = start(prototype, hold);
  if (!scheduler) {
    return false;
  }
  const auto deadline = Clock::now() + 4s;
  // Do not request a frame until every worker owns its native read lease.
  while (!hold.all_arrived() && Clock::now() < deadline) {
    yield();
  }
  if (!hold.all_arrived()) {
    hold.release();
    PyErr_SetString(PyExc_AssertionError,
                    "Scheduler workers did not reach native checkpoint");
    return false;
  }
  int callbacks = 0;
  if (BKE_mixar_task_access_registry().snapshot().active_tasks != 10) {
    hold.release();
    PyErr_SetString(PyExc_AssertionError,
                    "Expected ten actual native read leases");
    return false;
  }
  const bool early_denied = denied(scheduler->result());
  bool valid = early_denied;
  const Tick first_tick = scheduler->tick([&] { ++callbacks; });
  valid &= first_tick == Tick::Waiting && callbacks == 0;
  valid &= scheduler->snapshot().pending_frame && BPY_task_main_frame_busy() &&
           !BPY_task_main_access_active();
  bool foreign_rejected = false;
  std::thread foreign([&] {
    const auto gil = PyGILState_Ensure();
    foreign_rejected = !scheduler->request_cancel() && denied(nullptr);
    foreign_rejected &=
        scheduler->tick([] {}) == Tick::Error && denied(nullptr);
    foreign_rejected &= denied(scheduler->result());
    PyGILState_Release(gil);
  });
  Py_BEGIN_ALLOW_THREADS foreign.join();
  Py_END_ALLOW_THREADS valid &= foreign_rejected &&
                                !scheduler->snapshot().cancel_requested &&
                                scheduler->snapshot().ticks == 1;
  if (!valid) {
    const auto state = scheduler->snapshot();
    PyErr_Format(PyExc_AssertionError,
                 "Scheduler pending frame: early=%d tick=%d callbacks=%d "
                 "pending=%d busy=%d grant=%d foreign=%d cancel=%d ticks=%llu",
                 early_denied, int(first_tick), callbacks, state.pending_frame,
                 BPY_task_main_frame_busy(), BPY_task_main_access_active(),
                 foreign_rejected, state.cancel_requested,
                 static_cast<unsigned long long>(state.ticks));
    hold.release();
    return false;
  }
  if (mode == 5) {
    bool barrier_released = false;
    std::thread watcher([&] {
      const auto limit = Clock::now() + 3s;
      while (BKE_mixar_task_access_registry().snapshot().barrier &&
             Clock::now() < limit) {
        std::this_thread::yield();
      }
      barrier_released = !BKE_mixar_task_access_registry().snapshot().barrier;
      hold.release();
    });
    PyErr_SetString(PyExc_ValueError,
                    "preserved-through-scheduler-destruction");
    scheduler
        .reset(); // Must release its pending barrier BEFORE blocking cleanup.
    valid &= PyErr_ExceptionMatches(PyExc_ValueError);
    PyErr_Clear();
    Py_BEGIN_ALLOW_THREADS watcher.join();
    Py_END_ALLOW_THREADS return valid && barrier_released && !hold.watchdog &&
        !BPY_task_batch_active() && BPY_task_host_active() &&
        !BPY_task_main_frame_busy();
  }
  if (mode == 1) {
    valid &= scheduler->request_cancel() && scheduler->snapshot().pending_frame;
    valid &= scheduler->tick([&] { ++callbacks; }) == Tick::Control &&
             callbacks == 0;
    valid &=
        !scheduler->snapshot().pending_frame && !BPY_task_main_frame_busy();
  }
  hold.release();
  bool intent_from_frame = false, saw_exception = false;
  auto frame = [&] {
    ++callbacks;
    valid &= BPY_task_main_access_active() && BPY_task_main_frame_busy() &&
             BKE_mixar_task_access_registry().snapshot().active_tasks == 0;
    if (hold.python_ready != 10 || intent_from_frame || mode == 1) {
      return;
    }
    if (mode == 0) {
      hold.proceed = true;
      return;
    }
    valid &= scheduler->tick([] {}) == Tick::Error && denied(nullptr);
    valid &= denied(scheduler->result());
    valid &=
        scheduler->request_cancel() && scheduler->snapshot().cancel_requested &&
        scheduler->snapshot().finalizations == 0 && BPY_task_batch_active();
    intent_from_frame = true;
    if (mode == 3) {
      PyErr_SetString(PyExc_KeyError, "scheduler-frame-failure");
    }
    if (mode == 4) {
      throw std::runtime_error("scheduler-frame-failure");
    }
  };
  const auto finish_deadline = Clock::now() + 5s;
  while (!scheduler->snapshot().finished && Clock::now() < finish_deadline) {
    Tick tick = Tick::Waiting;
    try {
      tick = scheduler->tick(frame);
    } catch (const std::runtime_error &) {
      valid &= mode == 4;
      saw_exception = true;
    }
    if (tick == Tick::Error) {
      valid &= mode == 3 && PyErr_ExceptionMatches(PyExc_KeyError);
      PyErr_Clear();
      saw_exception = true;
    }
    if (saw_exception) {
      valid &= !BPY_task_main_access_active() && !BPY_task_main_frame_busy();
    }
    yield();
  }
  valid &= scheduler->snapshot().finished &&
           scheduler->snapshot().finalizations == 1 &&
           !BPY_task_batch_active() && BPY_task_host_active() && !hold.watchdog;
  valid &= mode < 2 || (intent_from_frame && (saw_exception == (mode >= 3)));
  if (!stage(valid, "frame and completion boundary")) {
    return false;
  }
  if (scheduler->snapshot().finished) {
    valid &= result_checks(*scheduler, mode);
    if (!stage(valid, "worker outcomes")) {
      return false;
    }
    int after = 0;
    valid &= scheduler->tick([&] { ++after; }) == Tick::Finished &&
             after == 0 && scheduler->snapshot().finalizations == 1;
    auto next = prototype;
    next.source = "__result__ = 77\n";
    next.checkpoint = {};
    auto *followup = BPY_task_scripts_run({next}, {nullptr, Clock::now() + 2s});
    valid &= followup != nullptr;
    Py_XDECREF(followup);
    valid &= result_checks(*scheduler, mode);
  }
  return stage(valid, "cached result and followup");
}
} // namespace

bool BPY_task_scheduler_probe(const BPYTaskScript &prototype) {
  for (int mode = 0; mode < 6; ++mode) {
    if (!run(prototype, mode)) {
      if (!PyErr_Occurred()) {
        PyErr_Format(PyExc_AssertionError, "Script scheduler case %d failed",
                     mode);
      }
      return false;
    }
  }
  return true;
}
