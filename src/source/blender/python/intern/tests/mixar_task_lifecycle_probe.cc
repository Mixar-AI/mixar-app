/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_lifecycle_probe.hh"
#include "../../BPY_task_lifecycle.hh"
#include "../bpy_task_lifecycle.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "../../../windowmanager/wm.hh"
#include <condition_variable>
#include <mutex>
#include <thread>

namespace {
using Lifecycle = BPYTaskLifecycle;
using Tick = Lifecycle::Tick;
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
struct Hold {
  blender::mixar::parallel::NativeHandle handle;
  uint64_t epoch;
  std::mutex mutex;
  std::condition_variable changed;
  int arrived = 0;
  bool released = false, watchdog = false;
  std::atomic<int> edited = 0;
  std::atomic<bool> proceed = false;
  explicit Hold(const BPYTaskScript &prototype)
      : handle(prototype.handle), epoch(prototype.epoch) {}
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
  auto *hold =
      static_cast<Hold *>(PyCapsule_GetPointer(self, "lifecycle-hold"));
  if (!hold) {
    return nullptr;
  }
  ++hold->edited;
  Py_RETURN_NONE;
}
PyObject *proceed(PyObject *self, PyObject *) {
  auto *hold =
      static_cast<Hold *>(PyCapsule_GetPointer(self, "lifecycle-hold"));
  return hold ? PyBool_FromLong(hold->proceed) : nullptr;
}
PyMethodDef mark_def = {"mark", mark, METH_NOARGS, nullptr};
PyMethodDef proceed_def = {"proceed", proceed, METH_NOARGS, nullptr};

bool start(Lifecycle &owner, const BPYTaskScript &prototype, Hold &hold) {
  PyObject *capsule = PyCapsule_New(&hold, "lifecycle-hold", nullptr);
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
    script.filename = "<lifecycle-" + std::to_string(i) + ">";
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
    PyErr_Format(PyExc_AssertionError, "Lifecycle probe failed at %s", label);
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
bool outcome(Lifecycle &owner, int mode) {
  PyObject *result = owner.result(), *again = owner.result();
  bool valid = result && result == again;
  if (result) {
    auto *rows = PyDict_GetItemString(result, "tasks");
    valid &= PyList_GET_SIZE(rows) == 10;
    for (int i = 0; i < 10; ++i) {
      auto *row = PyList_GET_ITEM(rows, i);
      auto *error = PyDict_GetItemString(row, "error");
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
  Location location(prototype.active_object);
  if (PyErr_Occurred()) {
    return false;
  }
  Hold hold(prototype);
  auto owner = Lifecycle::open();
  if (!owner || !start(*owner, prototype, hold)) {
    return false;
  }
  const auto deadline = Clock::now() + 4s;
  while (!hold.ready() && Clock::now() < deadline) {
    yield();
  }
  bool valid = hold.ready() &&
               BKE_mixar_task_access_registry().snapshot().active_tasks == 10;
  if (!stage(valid, "ten native holders")) {
    hold.release();
    return false;
  }
  valid &= denied(!owner->close()) && denied(!owner->take_exit());
  auto nested = Lifecycle::open();
  valid &= denied(!nested);
  bool foreign_rejected = false;
  std::thread foreign([&] {
    const auto gil = PyGILState_Ensure();
    foreign_rejected = !BPY_task_defer_exit(81) && !PyErr_Occurred();
    foreign_rejected &= denied(!owner->close());
    foreign_rejected &= denied(owner->tick([] {}) == Tick::Error);
    foreign_rejected &= denied(!owner->take_exit());
    PyGILState_Release(gil);
  });
  Py_BEGIN_ALLOW_THREADS foreign.join();
  Py_END_ALLOW_THREADS valid &=
      foreign_rejected && !owner->snapshot().exit_pending;
  int frames = 0;
  valid &= owner->tick([&] { ++frames; }) == Tick::Waiting && frames == 0 &&
           BPY_task_main_frame_busy();
  if (!stage(valid, "pending frame and control rejection")) {
    hold.release();
    return false;
  }
  if (mode == 4) {
    bool released = false;
    std::thread watcher([&] {
      const auto limit = Clock::now() + 3s;
      while (BKE_mixar_task_access_registry().snapshot().barrier &&
             Clock::now() < limit) {
        std::this_thread::yield();
      }
      released = !BKE_mixar_task_access_registry().snapshot().barrier;
      hold.release();
    });
    PyErr_SetString(PyExc_ValueError,
                    "preserved-through-lifecycle-destruction");
    owner.reset();
    valid &= PyErr_ExceptionMatches(PyExc_ValueError);
    PyErr_Clear();
    Py_BEGIN_ALLOW_THREADS watcher.join();
    Py_END_ALLOW_THREADS auto replacement = Lifecycle::open();
    valid &= replacement && replacement->close();
    return stage(valid && released && !hold.watchdog &&
                     !BPY_task_host_active() && !BPY_task_batch_active(),
                 "emergency destruction");
  }
  if (mode == 1) {
    // Actual native WM entry, deliberately with no context. Deferral must
    // return before any context/scene/window lookup or shutdown action.
    Py_BEGIN_ALLOW_THREADS WM_exit_request(nullptr, 73);
    Py_END_ALLOW_THREADS valid &=
        owner->snapshot().exit_pending && BPY_task_main_frame_busy();
    valid &= owner->tick([&] { ++frames; }) == Tick::Control && frames == 0 &&
             !BPY_task_main_frame_busy();
  }
  hold.release();
  bool requested = mode == 1, raised = false;
  auto frame = [&] {
    ++frames;
    valid &= !requested && BPY_task_main_access_active();
    if (hold.edited != 10) {
      return;
    }
    if (mode == 0) {
      hold.proceed = true;
      return;
    }
    if (mode == 3) {
      wm_exit_schedule_delayed(nullptr);
    } else {
      WM_exit_request(nullptr, 74);
    }
    WM_exit_request(nullptr, 99); // First request wins; no extra continuation.
    requested = true;
    valid &= owner->snapshot().exit_pending && BPY_task_host_active() &&
             BPY_task_batch_active() && !owner->snapshot().finished;
    valid &= denied(!owner->close()) && denied(!owner->take_exit()) &&
             denied(owner->tick([] {}) == Tick::Error);
    if (mode == 3) {
      PyErr_SetString(PyExc_KeyError, "exit-request-frame-failure");
    }
  };
  const auto finish_deadline = Clock::now() + 5s;
  while (!owner->snapshot().finished && Clock::now() < finish_deadline) {
    const auto tick = owner->tick(frame);
    if (tick == Tick::Error) {
      valid &= mode == 3 && PyErr_ExceptionMatches(PyExc_KeyError) && !raised;
      PyErr_Clear();
      raised = true;
    }
    yield();
  }
  valid &= owner->snapshot().finished && BPY_task_host_active() &&
           !BPY_task_batch_active() && !BPY_task_main_frame_busy() &&
           !hold.watchdog;
  valid &= raised == (mode == 3) && requested == (mode != 0);
  if (!stage(valid, "drain and finalization")) {
    return false;
  }
  valid &= outcome(*owner, mode) && (mode == 1 || location.edited());
  valid &= denied(!owner->take_exit()); // Persistence still owns the host.
  if (!stage(valid, "outcome and preserved edits")) {
    return false;
  }
  valid &= owner->close() && owner->close() && !BPY_task_host_active();
  const auto exit = owner->take_exit();
  valid &= mode == 0 ? !exit
                     : exit && *exit == (mode == 1   ? 73
                                         : mode == 2 ? 74
                                                     : 0);
  valid &= !owner->take_exit() && !PyErr_Occurred() && !BPY_task_defer_exit(88);
  auto replacement = Lifecycle::open();
  owner.reset(); // A closed prior owner cannot unregister its successor.
  if (replacement) {
    WM_exit_request(nullptr, 31);
    valid &= replacement->snapshot().exit_pending && replacement->close();
    const auto next_exit = replacement->take_exit();
    valid &= next_exit && *next_exit == 31;
  } else {
    valid = false;
  }
  return stage(valid, "closed owner and continuation");
}

bool before_start(const BPYTaskScript &prototype) {
  auto owner = Lifecycle::open();
  if (!owner) {
    return false;
  }
  WM_exit_request(nullptr, 72);
  auto script = prototype;
  script.source = "raise AssertionError('Started after exit request')\n";
  script.checkpoint = {};
  bool valid = denied(!owner->start({script}, {nullptr, Clock::now() + 2s}));
  valid &= !BPY_task_batch_active() && owner->close();
  const auto code = owner->take_exit();
  valid &= code && *code == 72;
  owner.reset();
  owner = Lifecycle::open();
  if (!owner) { return false; }
  const BPYTaskContinuation action = [](bContext *) {};
  valid &= BPY_task_defer_continuation(action);
  WM_exit_request(nullptr, 83);
  valid &= owner->snapshot().continuation_pending && !owner->snapshot().exit_pending;
  valid &= denied(!owner->take_continuation());
  valid &= denied(!owner->start({script}, {nullptr, Clock::now() + 2s}));
  valid &= owner->close() && owner->take_continuation() == action &&
           !owner->take_continuation() && !owner->take_exit();
  return stage(valid, "exit or continuation before start");
}
} // namespace

bool BPY_task_lifecycle_probe(const BPYTaskScript &prototype) {
  for (int mode = 0; mode < 5; ++mode) {
    if (!run(prototype, mode)) {
      return false;
    }
  }
  return before_start(prototype);
}
