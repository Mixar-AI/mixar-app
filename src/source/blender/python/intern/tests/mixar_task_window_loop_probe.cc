/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_window_loop_probe.hh"
#include "../../BPY_extern.hh"
#include "../../BPY_task_lifecycle.hh"
#include "../bpy_capi_utils.hh"
#include "../bpy_task_window_loop.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "WM_api.hh"
#include "WM_types.hh"
#include "../../../windowmanager/wm.hh"
#include "../../../windowmanager/wm_window.hh"
#include <condition_variable>
#include <mutex>
#include <stdexcept>
#include <thread>

namespace {
using Lifecycle = BPYTaskLifecycle;
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
struct Proof {
  bool python_cleanup = false, native_cleanup = false, check_native = false;
};
struct Hold {
  blender::mixar::parallel::NativeHandle handle;
  uint64_t epoch;
  Proof *proof = nullptr;
  std::mutex mutex;
  std::condition_variable changed;
  int arrived = 0;
  bool released = false, watchdog = false;
  std::atomic<int> edited = 0;
  std::atomic<bool> proceed = false;
  explicit Hold(const BPYTaskScript &prototype)
      : handle(prototype.handle), epoch(prototype.epoch) {}
  ~Hold() {
    if (!proof || !proof->check_native) {
      return;
    }
    BPYTaskHostScope host;
    BPYTaskBatchScope batch;
    proof->native_cleanup = BLI_thread_is_main() && PyGILState_Check() &&
                            !BPY_task_host_active() &&
                            BPY_task_window_loop_owned();
    proof->native_cleanup &=
        !host.enter() && PyErr_ExceptionMatches(PyExc_RuntimeError);
    PyErr_Clear();
    proof->native_cleanup &=
        !batch.enter() && PyErr_ExceptionMatches(PyExc_RuntimeError);
    PyErr_Clear();
  }
  static bool enter(void *data) {
    auto &self = *static_cast<Hold *>(data);
    using namespace blender::mixar::parallel;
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
  bool ready() {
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
  auto *hold = static_cast<Hold *>(PyCapsule_GetPointer(self, "window-hold"));
  if (!hold) {
    return nullptr;
  }
  ++hold->edited;
  Py_RETURN_NONE;
}
PyObject *proceed(PyObject *self, PyObject *) {
  auto *hold = static_cast<Hold *>(PyCapsule_GetPointer(self, "window-hold"));
  return hold ? PyBool_FromLong(hold->proceed) : nullptr;
}
PyMethodDef mark_def = {"mark", mark, METH_NOARGS, nullptr};
PyMethodDef proceed_def = {"proceed", proceed, METH_NOARGS, nullptr};

bool start(Lifecycle &owner, const BPYTaskScript &prototype, Hold &hold) {
  PyObject *capsule = PyCapsule_New(&hold, "window-hold", nullptr);
  PyObject *marked = capsule ? PyCFunction_New(&mark_def, capsule) : nullptr;
  PyObject *proceeding =
      capsule ? PyCFunction_New(&proceed_def, capsule) : nullptr;
  std::vector<BPYTaskScript> scripts(10, prototype);
  std::vector<PyObject *> bindings;
  bool valid = marked && proceeding;
  for (int i = 0; valid && i < 10; ++i) {
    auto &script = scripts[i];
    script.bindings = Py_BuildValue(
        "{s:O,s:O,s:O,s:O,s:i}", "mesh", prototype.mesh, "obj",
        prototype.active_object ? prototype.active_object : Py_None, "mark",
        marked, "proceed", proceeding, "index", i);
    valid = script.bindings != nullptr;
    bindings.push_back(script.bindings);
    script.filename = "<window-" + std::to_string(i) + ">";
    script.checkpoint = {Hold::enter, &hold};
    script.source = R"PY(
from array import array
from mathutils import Matrix
values = array('f', [0]) * (len(mesh.vertices) * 3)
mesh.vertices.foreach_get('co', values)
mesh.transform(Matrix.Identity(4))
if obj is not None:
    for attempt in range(20):
        try:
            obj.location.z = 3
        except BlockingIOError:
            continue
        break
    else:
        raise AssertionError('Lifecycle edit remained conflicted')
mark()
while not proceed():
    pass
__result__ = index
)PY";
  }
  const bool started =
      valid && owner.start(scripts, {nullptr, Clock::now() + 20s});
  for (auto *value : bindings) {
    Py_XDECREF(value);
  }
  Py_XDECREF(proceeding);
  Py_XDECREF(marked);
  Py_XDECREF(capsule);
  return started;
}
void yield() {
  Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
  Py_END_ALLOW_THREADS
}
bool denied(bool failed) {
  const bool valid = failed && PyErr_ExceptionMatches(PyExc_RuntimeError);
  PyErr_Clear();
  return valid;
}
bool stage(bool valid, const char *label) {
  if (!valid && !PyErr_Occurred()) {
    PyErr_Format(PyExc_AssertionError, "Window loop probe failed at %s", label);
  }
  return valid;
}
struct Location {
  PyObject *obj, *original = nullptr;
  explicit Location(PyObject *obj) : obj(obj) {
    if (obj && obj != Py_None) {
      PyObject *value = PyObject_GetAttrString(obj, "location");
      original = value ? PySequence_Tuple(value) : nullptr;
      Py_XDECREF(value);
    }
  }
  ~Location() {
    // Declared before the owner: emergency drain/release precedes restoration.
    PyObject *error = PyErr_GetRaisedException();
    if (original) {
      PyObject_SetAttrString(obj, "location", original);
    }
    Py_XDECREF(original);
    PyErr_Clear();
    PyErr_SetRaisedException(error);
  }
  bool edited() {
    if (!original) {
      return !PyErr_Occurred();
    }
    PyObject *value = PyObject_GetAttrString(obj, "location");
    PyObject *z = value ? PyObject_GetAttrString(value, "z") : nullptr;
    const bool valid = z && PyFloat_AsDouble(z) == 3;
    Py_XDECREF(z);
    Py_XDECREF(value);
    return valid;
  }
};

struct Capture {
  PyObject *capsule = nullptr;
  ~Capture() { Py_XDECREF(capsule); }
};
void capsule_cleanup(PyObject *capsule) {
  auto *proof =
      static_cast<Proof *>(PyCapsule_GetPointer(capsule, "window-proof"));
  if (proof) {
    proof->python_cleanup =
        BLI_thread_is_main() && PyGILState_Check() && BPY_task_host_active() &&
        !BPY_task_batch_active() && BPY_task_window_loop_owned();
  }
}
struct Drain {
  bContext *C;
  std::weak_ptr<Hold> hold;
  ~Drain() {
    if (auto value = hold.lock()) {
      value->release();
    }
    BPY_task_window_loop_shutdown(C);
  }
};
int replay_count = 0;
bool replay_valid = false;
void replay_probe(bContext *C) {
  ++replay_count;
  replay_valid = C && BLI_thread_is_main() && !BPY_task_host_active() &&
                 !BPY_task_batch_active() && !BPY_task_window_loop_owned() &&
                 !BPY_task_main_frame_busy();
}
void request(int mode) {
  if (mode == 10 || mode == 11) {
    wm_quit_with_optional_confirmation_prompt(nullptr, nullptr);
  } else if (mode >= 8) {
    BPY_task_defer_continuation(replay_probe);
  } else {
    WM_exit_request(nullptr, mode == 1 ? 66 : 0);
  }
  // First pending action wins across raw exits and native continuations.
  WM_exit_request(nullptr, 99);
  BPY_task_defer_continuation(replay_probe);
}

bool run(const BPYTaskScript &prototype, int mode) {
  const bool pending_request = mode == 1 || mode == 8 || mode == 10;
  replay_count = 0;
  replay_valid = false;
  auto *C = BPY_context_get();
  Location location(prototype.active_object);
  if (!C || PyErr_Occurred()) {
    return false;
  }
  Proof proof;
  auto hold = std::make_shared<Hold>(prototype);
  hold->proof = &proof;
  auto *held = hold.get();
  std::weak_ptr<Hold> weak = hold;
  auto owner = Lifecycle::open();
  if (!owner || !start(*owner, prototype, *hold)) {
    return false;
  }
  // This guard drains the loop before borrowed proof/location state dies.
  Drain drain{C, weak};
  const auto ready_deadline = Clock::now() + 4s;
  while (!hold->ready() && Clock::now() < ready_deadline) {
    yield();
  }
  if (!stage(hold->ready() &&
                 BKE_mixar_task_access_registry().snapshot().active_tasks == 10,
             "holders")) {
    hold->release();
    return false;
  }
  bool valid = true;
  int completions = 0, frames = 0;
  bool saw_error = false, requested = false;
  auto *borrowed_owner = owner.get();
  auto capture = std::make_shared<Capture>();
  capture->capsule = PyCapsule_New(&proof, "window-proof", capsule_cleanup);
  if (!capture->capsule) {
    hold->release();
    return false;
  }
  BPYTaskWindowCompletion completion = [&, capture](PyObject *result,
                                                    PyObject *error) {
    ++completions;
    saw_error = error != nullptr;
    valid &= BPY_task_host_active() && !BPY_task_batch_active() &&
             !BPY_task_main_frame_busy() && result != nullptr;
    if (result) {
      auto *rows = PyDict_GetItemString(result, "tasks");
      valid &= rows && PyList_Check(rows) && PyList_GET_SIZE(rows) == 10;
      if (rows && PyList_Check(rows)) {
        for (Py_ssize_t i = 0; i < PyList_GET_SIZE(rows); ++i) {
          auto *row = PyList_GET_ITEM(rows, i);
          auto *failure = PyDict_GetItemString(row, "error");
          valid &= mode == 0 ? failure == Py_None
                             : failure && PyErr_GivenExceptionMatches(
                                              failure, PyExc_InterruptedError);
        }
      }
    }
    valid &= (pending_request || mode == 7 || location.edited());
    auto nested = BPY_task_window_loop_step(C, [&] { valid = false; });
    valid &= nested.handled && nested.failed && !nested.completed &&
             !PyErr_Occurred();
    valid &= denied(!borrowed_owner->close()) &&
             denied(!borrowed_owner->take_exit()) &&
             denied(!borrowed_owner->take_continuation());
    if (mode == 5 || mode == 12) {
      return false;
    }
    if (mode == 6) {
      throw std::runtime_error("completion injection");
    }
    return true;
  };
  bool foreign_rejected = false;
  std::thread foreign([&] {
    auto step = BPY_task_window_loop_step(C, [] {});
    foreign_rejected = step.handled && step.failed && !step.completed;
    foreign_rejected &= !BPY_task_defer_continuation(replay_probe);
    const auto gil = PyGILState_Ensure();
    foreign_rejected &= denied(!owner->take_continuation());
    foreign_rejected &=
        denied(!BPY_task_window_loop_submit(owner, completion, hold));
    PyGILState_Release(gil);
  });
  Py_BEGIN_ALLOW_THREADS foreign.join();
  Py_END_ALLOW_THREADS valid &= foreign_rejected && owner != nullptr;
  valid &= BPY_task_window_loop_submit(owner, completion, hold) && !owner;
  if (!stage(valid, "ownership transfer")) {
    hold->release();
    return false;
  }
  proof.check_native = true;
  completion = {};
  capture.reset();
  hold.reset(); // The window owner now retains native policy data.
  auto invalid = BPY_task_window_loop_step(nullptr, [] {});
  valid &= invalid.handled && invalid.failed && BPY_task_window_loop_owned();
  auto pending = BPY_task_window_loop_step(C, [&] { ++frames; });
  valid &= pending.handled && !pending.frame_ran && !pending.completed &&
           BPY_task_main_frame_busy() && frames == 0;
  if (!stage(valid, "pending frame")) {
    return false;
  }
  if (mode == 7) {
    // Emergency shutdown must drop its OWN pending frame before draining.
    held->release();
    PyErr_SetString(PyExc_ValueError, "shutdown outer error");
    BPY_task_window_loop_shutdown(C);
    valid &= PyErr_ExceptionMatches(PyExc_ValueError);
    PyErr_Clear();
    return stage(valid && completions == 1 && weak.expired() &&
                     proof.python_cleanup && proof.native_cleanup &&
                     !BPY_task_window_loop_owned(),
                 "emergency pending drain");
  }
  if (pending_request) {
    BPYTaskWindowStep control;
    PyErr_SetString(PyExc_ValueError, "detached outer error");
    Py_BEGIN_ALLOW_THREADS request(mode);
    control = BPY_task_window_loop_step(C, [&] { ++frames; });
    Py_END_ALLOW_THREADS valid &= PyErr_ExceptionMatches(PyExc_ValueError);
    PyErr_Clear();
    valid &= control.handled && !control.frame_ran && !control.completed &&
             !BPY_task_main_frame_busy() && frames == 0;
    requested = true;
  }
  held->release();
  auto frame = [&] {
    ++frames;
    valid &= BPY_task_main_access_active() && !requested;
    if (held->edited != 10) {
      return;
    }
    if (mode == 0) {
      held->proceed = true;
      return;
    }
    requested = true;
    if (mode != 3) {
      request(mode);
    }
    if (mode == 3) {
      PyErr_SetString(PyExc_KeyError, "window frame error");
    }
    if (mode == 4 || mode == 13) {
      throw std::runtime_error("window frame exception");
    }
  };
  BPYTaskWindowStep final;
  const auto deadline = Clock::now() + 5s;
  while (!final.completed && Clock::now() < deadline) {
    final = BPY_task_window_loop_step(C, frame);
    yield();
  }
  valid &= final.completed && completions == 1 && weak.expired() &&
           proof.python_cleanup && proof.native_cleanup &&
           !BPY_task_host_active() && !BPY_task_window_loop_owned() &&
           !PyErr_Occurred();
  valid &= saw_error == (mode == 3 || mode == 4 || mode == 13);
  valid &= final.failed == ((mode >= 3 && mode <= 6) || mode >= 12);
  if (mode == 1 || mode == 2 || mode == 4) {
    valid &= final.exit_code && *final.exit_code == (mode == 1 ? 66 : 0);
  } else {
    valid &= !final.exit_code;
  }
  valid &= bool(final.continuation) == (mode >= 8 && mode != 12);
  if (final.continuation && mode != 10 && mode != 11) {
    valid &= final.continuation == replay_probe && replay_count == 0;
    Py_BEGIN_ALLOW_THREADS final.continuation(C);
    Py_END_ALLOW_THREADS valid &= replay_count == 1 && replay_valid;
  }
  auto inactive = BPY_task_window_loop_step(C, [&] { valid = false; });
  valid &= !inactive.handled && !inactive.completed && !inactive.exit_code &&
           !inactive.continuation;
  auto next = Lifecycle::open();
  if (next && (mode == 10 || mode == 11) && final.continuation) {
    // Invoke the real resume function with a fresh context. A successor owner
    // intercepts it again so the diagnostic can verify it without quitting.
    valid &= final.continuation != replay_probe;
    final.continuation(C);
    valid &=
        next->snapshot().continuation_pending || next->snapshot().exit_pending;
  }
  valid &= next && next->close();
  if (next) {
    const auto continuation = next->take_continuation();
    const auto exit = next->take_exit();
    valid &= (mode == 10 || mode == 11) ? bool(continuation) != bool(exit)
                                        : !continuation && !exit;
    valid &= !next->take_continuation() && !next->take_exit();
  }
  return stage(valid, "completion and cleanup");
}
} // namespace

bool BPY_task_window_loop_probe(const BPYTaskScript &prototype) {
  auto owner = Lifecycle::open();
  if (!owner) {
    return false;
  }
  bool valid = denied(!BPY_task_window_loop_submit(
      owner, [](PyObject *, PyObject *) { return true; }));
  valid &= owner != nullptr && owner->close();
  owner.reset();
  if (!stage(valid, "unstarted owner")) {
    return false;
  }
  for (int mode = 0; mode < 14; ++mode) {
    if (!run(prototype, mode)) {
      return false;
    }
  }
  return true;
}
