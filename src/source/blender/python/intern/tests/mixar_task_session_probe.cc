/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_session_probe.hh"
#include "../bpy_task_admission.hh"
#include "BKE_mixar_task_lifetime.hh"
#include <condition_variable>
#include <mutex>
#include <thread>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
struct Hold {
  std::mutex mutex;
  std::condition_variable changed;
  int arrived = 0;
  bool released = false, watchdog = false;
  static bool enter(void *data) {
    auto &self = *static_cast<Hold *>(data);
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

constexpr const char *source = R"PY(
from mathutils import Matrix
from array import array
values = array('f', [0]) * (len(mesh.vertices) * 3)
mesh.vertices.foreach_get('co', values)
mesh.transform(Matrix.Translation((0, 0, 0)))
if obj is not None:
    obj.location.x = obj.location.x
print('ASYNC', index)
__result__ = index
)PY";

std::unique_ptr<BPYTaskScriptSession> start(const BPYTaskScript &prototype,
                                            Hold &hold) {
  std::vector<BPYTaskScript> scripts(10, prototype);
  std::vector<PyObject *> bindings;
  for (int i = 0; i < 10; ++i) {
    auto &script = scripts[i];
    script.bindings = Py_BuildValue(
        "{s:O,s:O,s:i}", "mesh", prototype.mesh, "obj",
        prototype.active_object ? prototype.active_object : Py_None, "index",
        i);
    if (!script.bindings) {
      for (auto *value : bindings) {
        Py_DECREF(value);
      }
      return nullptr;
    }
    bindings.push_back(script.bindings);
    script.source = source;
    script.filename = "<async-session-" + std::to_string(i) + ">";
    script.checkpoint = {Hold::enter, &hold};
  }
  auto session =
      BPYTaskScriptSession::start(scripts, {nullptr, Clock::now() + 20s});
  // Neither the caller's vector, binding dicts, source strings nor policy
  // stack survive this return. Workers still need their copied globals/root
  // owners, filename, epoch and native checkpoint specification.
  for (auto *value : bindings) {
    Py_DECREF(value);
  }
  return session;
}

bool run(const BPYTaskScript &prototype, int mode) {
  Hold hold;
  auto session = start(prototype, hold);
  if (!session) {
    return false;
  }
  bool valid = BPY_task_batch_active();
  const auto deadline = Clock::now() + 4s;
  int main_ticks = 0;
  while (!hold.all_arrived() && !session->ready() && Clock::now() < deadline) {
    session->poll();
    ++main_ticks;
    Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
    Py_END_ALLOW_THREADS
  }
  if (!hold.all_arrived() || session->ready()) {
    hold.release();
    session->wait();
    PyObject *batch = session->finish();
    if (batch) {
      auto *rows = PyDict_GetItemString(batch, "tasks");
      for (Py_ssize_t i = 0; i < PyList_GET_SIZE(rows); ++i) {
        auto *error = PyDict_GetItemString(PyList_GET_ITEM(rows, i), "error");
        if (error != Py_None) {
          PyErr_SetRaisedException(Py_NewRef(error));
          break;
        }
      }
      Py_DECREF(batch);
    }
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_AssertionError,
                      "Workers did not remain at the asynchronous checkpoint");
    }
    return false;
  }
  for (int i = 0; i < 3; ++i) {
    valid &= !session->poll() && !PyErr_Occurred();
    ++main_ticks; // Main retains control while all ten workers remain live.
  }
  PyObject *premature = session->finish();
  valid &= !premature && PyErr_ExceptionMatches(PyExc_RuntimeError);
  Py_XDECREF(premature);
  PyErr_Clear();
  auto nested_script = prototype;
  nested_script.source = "raise AssertionError('Nested batch was admitted')\n";
  nested_script.checkpoint = {};
  auto nested = BPYTaskScriptSession::start({nested_script},
                                            {nullptr, Clock::now() + 2s});
  valid &= !nested && PyErr_ExceptionMatches(PyExc_RuntimeError);
  PyErr_Clear();
  bool excluded = false;
  std::thread foreign([&] {
    const auto gil = PyGILState_Ensure();
    BPYTaskLegacyScope legacy;
    excluded = !legacy.enter() && PyErr_ExceptionMatches(PyExc_RuntimeError);
    PyErr_Clear();
    PyGILState_Release(gil);
  });
  Py_BEGIN_ALLOW_THREADS foreign.join();
  Py_END_ALLOW_THREADS valid &= excluded;
  if (mode == 1) {
    session->cancel();
  }
  hold.release();
  if (mode == 2) {
    PyErr_SetString(PyExc_ValueError, "preserved-through-session-destructor");
    session.reset(); // Emergency cancellation/drain, no abandoned threads.
    valid &= PyErr_ExceptionMatches(PyExc_ValueError);
    PyErr_Clear();
  } else {
    while (!session->ready()) {
      session->poll();
      ++main_ticks;
      Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
      Py_END_ALLOW_THREADS
    }
    PyObject *result = session->finish();
    PyObject *again = session->finish();
    valid &= result && again == result && !BPY_task_batch_active();
    if (result) {
      PyObject *rows = PyDict_GetItemString(result, "tasks");
      valid &= PyList_GET_SIZE(rows) == 10;
      for (int i = 0; i < 10; ++i) {
        PyObject *row = PyList_GET_ITEM(rows, i);
        PyObject *error = PyDict_GetItemString(row, "error");
        if (mode == 0) {
          valid &= error == Py_None &&
                   PyLong_AsLong(PyDict_GetItemString(row, "result")) == i;
          const std::string expected =
              "<async-session-" + std::to_string(i) + ">";
          valid &=
              PyUnicode_CompareWithASCIIString(
                  PyDict_GetItemString(row, "filename"), expected.c_str()) == 0;
        } else {
          valid &= PyErr_GivenExceptionMatches(error, PyExc_InterruptedError);
        }
      }
    }
    // Finalized sessions may remain alive while another batch executes.
    BPYTaskScript next = prototype;
    next.source = "__result__ = 77\n";
    next.checkpoint = {};
    PyObject *followup =
        BPY_task_scripts_run({next}, {nullptr, Clock::now() + 2s});
    valid &= followup != nullptr;
    if (followup) {
      auto *row = PyList_GET_ITEM(PyDict_GetItemString(followup, "tasks"), 0);
      valid &= PyDict_GetItemString(row, "error") == Py_None &&
               PyLong_AsLong(PyDict_GetItemString(row, "result")) == 77;
    }
    Py_XDECREF(followup);
    PyObject *cached = session->finish();
    valid &= cached == result;
    Py_XDECREF(cached);
    Py_XDECREF(again);
    Py_XDECREF(result);
  }
  valid &= !hold.watchdog && main_ticks >= 3 && !BPY_task_batch_active() &&
           BKE_mixar_task_access_registry().snapshot().active_tasks == 0;
  return valid;
}
} // namespace

bool BPY_task_session_probe(const BPYTaskScript &prototype) {
  for (int mode = 0; mode < 3; ++mode) {
    if (!run(prototype, mode)) {
      if (!PyErr_Occurred()) {
        PyErr_Format(PyExc_AssertionError,
                     "Async script session case %d failed", mode);
      }
      return false;
    }
  }
  return true;
}
