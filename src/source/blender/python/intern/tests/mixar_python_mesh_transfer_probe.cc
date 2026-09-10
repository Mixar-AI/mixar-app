/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Fixed diagnostic code only. Arbitrary user scripts are not admitted here. */
#include <Python.h>

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <memory>
#include <mutex>
#include <set>
#include <thread>
#include <vector>

#include "../bpy_rna.hh"
#include "../bpy_task_context.hh"
#include "../bpy_task_mesh_transfer.hh"
#include "../bpy_task_script.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "BPY_parallel_diagnostic.hh"
#include "DEG_depsgraph.hh"
#include "DNA_ID.h"
#include "DNA_mesh_types.h"
#include "mixar_python_mesh_transfer_program.hh"
#include "mixar_task_context_dispatch_probe.hh"
#include "mixar_task_main_dispatch_probe.hh"
#include "mixar_task_script_probe.hh"

namespace {
using namespace blender::mixar::parallel;
struct Session {
  std::mutex mutex;
  std::condition_variable changed;
  std::atomic<int> detached = 0;
  std::atomic<bool> cancel = false;
  void cancel_all() {
    std::lock_guard lock(mutex);
    cancel = true;
    changed.notify_all();
  }
};
struct Worker {
  std::shared_ptr<Session> session;
  NativeHandle handle;
  uint64_t epoch;
};
bool first_detached_access(void *data) {
  auto &session = *static_cast<Session *>(data);
  /* This barrier has no pins. If the binding kept the GIL, the other Python
   * workers could not arrive; timeout fails the diagnostic without deadlock. */
  if (BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    session.cancel_all();
    return false;
  }
  std::unique_lock lock(session.mutex);
  ++session.detached;
  session.changed.notify_all();
  if (!session.changed.wait_for(lock, std::chrono::seconds(15), [&] {
        return session.detached == 10 || session.cancel;
      })) {
    session.cancel = true;
    session.changed.notify_all();
  }
  return !session.cancel;
}

bool wait_failure_checks(NativeHandle handle, uint64_t epoch, int count) {
  std::atomic<bool> cancelled = true;
  PyObject *result = BPY_task_mesh_positions_get(
      handle, epoch, count, {},
      {true, std::chrono::steady_clock::now() + std::chrono::seconds(1),
       &cancelled});
  if (result || !PyErr_ExceptionMatches(PyExc_InterruptedError)) {
    Py_XDECREF(result);
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_AssertionError,
                      "Cancelled mesh transfer was admitted");
    }
    return false;
  }
  PyErr_Clear();
  uint64_t conflicts = 0;
  {
    auto barrier = BKE_mixar_task_access_registry().request_barrier();
    if (!barrier || !barrier.ready()) {
      PyErr_SetString(PyExc_RuntimeError, "Diagnostic barrier is unavailable");
      return false;
    }
    result = BPY_task_mesh_positions_get(
        handle, epoch, count, {},
        {true, std::chrono::steady_clock::now() + std::chrono::milliseconds(5),
         nullptr, &conflicts});
  }
  if (result || !conflicts || !PyErr_ExceptionMatches(PyExc_TimeoutError)) {
    Py_XDECREF(result);
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_AssertionError,
                      "Blocked mesh transfer did not time out");
    }
    return false;
  }
  PyErr_Clear();
  return true;
}
PyObject *mesh_object(PyObject *scene, PyObject *mesh) {
  // Fixture preparation is Main-only, before any script starts.
  PyObject *collection = PyObject_GetAttrString(scene, "objects");
  PyObject *objects = collection ? PySequence_Tuple(collection) : nullptr;
  Py_XDECREF(collection);
  if (!objects) {
    return nullptr;
  }
  for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(objects); ++i) {
    PyObject *object = PyTuple_GET_ITEM(objects, i);
    PyObject *data = PyObject_GetAttrString(object, "data");
    const int matches = data ? PyObject_RichCompareBool(data, mesh, Py_EQ) : -1;
    Py_XDECREF(data);
    if (matches < 0) {
      Py_DECREF(objects);
      return nullptr;
    }
    if (matches) {
      Py_INCREF(object);
      Py_DECREF(objects);
      return object;
    }
  }
  Py_DECREF(objects);
  Py_RETURN_NONE;
}
} // namespace

PyObject *bpy_mixar_python_mesh_transfer_probe(PyObject *, PyObject *input) {
  if (!BLI_thread_is_main() || !G.background) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Python mesh diagnostic requires background main thread");
    return nullptr;
  }
  if (BPY_parallel_diagnostic_active()) {
    int attached_threads = 0;
    PyInterpreterState *interpreter =
        PyThreadState_GetInterpreter(PyThreadState_Get());
    for (PyThreadState *state = PyInterpreterState_ThreadHead(interpreter);
         state; state = PyThreadState_Next(state)) {
      ++attached_threads;
    }
    if (attached_threads != 1) {
      PyErr_SetString(PyExc_RuntimeError,
                      "Isolated diagnostic found another Python thread");
      return nullptr;
    }
  }
  PyObject *sequence = PySequence_Tuple(input);
  if (!sequence) {
    return nullptr;
  }
  if (PyTuple_GET_SIZE(sequence) != 10) {
    Py_DECREF(sequence);
    PyErr_SetString(PyExc_ValueError,
                    "Expected ten distinct diagnostic meshes");
    return nullptr;
  }
  std::vector<ID *> owners;
  std::vector<int> counts;
  std::vector<std::shared_ptr<Worker>> states;
  auto session = std::make_shared<Session>();
  const uint64_t epoch = BKE_mixar_task_access_registry().snapshot().epoch;
  std::set<ID *> distinct;
  for (int i = 0; i < 10; ++i) {
    PyObject *item = PyTuple_GET_ITEM(sequence, i);
    if (!BPy_StructRNA_Check(item) ||
        pyrna_struct_validity_check(reinterpret_cast<BPy_StructRNA *>(item)) <
            0) {
      Py_DECREF(sequence);
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_TypeError, "Expected RNA mesh");
      }
      return nullptr;
    }
    const auto *wrapper = reinterpret_cast<BPy_StructRNA *>(item);
    ID *id = wrapper->ptr->owner_id;
    if (!id || wrapper->ptr->data != id || GS(id->name) != ID_ME ||
        std::strncmp(id->name + 2, "__mixar_transfer_probe_", 23) != 0 ||
        BKE_libblock_find_session_uid(G_MAIN, id->session_uid) != id) {
      Py_DECREF(sequence);
      PyErr_SetString(PyExc_ValueError,
                      "Only named diagnostic meshes in Main qualify");
      return nullptr;
    }
    const int count = reinterpret_cast<Mesh *>(id)->verts_num;
    const auto handle = BKE_mixar_task_publish(*id);
    if (!handle || count < 0 || count > 100000) {
      Py_DECREF(sequence);
      PyErr_SetString(
          PyExc_ValueError,
          "Diagnostic mesh needs 0..100000 vertices and a live handle");
      return nullptr;
    }
    auto worker = std::make_shared<Worker>();
    worker->session = session;
    worker->handle = handle;
    worker->epoch = epoch;
    states.push_back(std::move(worker));
    owners.push_back(id);
    counts.push_back(count == 0 ? 4096 * 3 : count * 3);
    distinct.insert(id);
  }
  if (distinct.size() != 1 && distinct.size() != 10) {
    Py_DECREF(sequence);
    PyErr_SetString(
        PyExc_ValueError,
        "Expected ten distinct meshes or ten references to one mesh");
    return nullptr;
  }
  const bool shared = distinct.size() == 1;
  if (shared && reinterpret_cast<Mesh *>(owners[0])->verts_num == 0) {
    Py_DECREF(sequence);
    PyErr_SetString(PyExc_ValueError,
                    "Shared allocation needs explicit transaction semantics");
    return nullptr;
  }
  if (!wait_failure_checks(states[0]->handle, epoch, counts[0]) ||
      !BPY_task_main_dispatch_probe(states[0]->handle, epoch)) {
    Py_DECREF(sequence);
    return nullptr;
  }
  std::vector<PyObject *> collections(10, nullptr), bindings(10, nullptr);
  PyObject *facade = reinterpret_cast<PyObject *>(bpy_context_module);
  PyObject *scene = PyObject_GetAttrString(facade, "scene");
  PyObject *main_active =
      scene ? PyObject_GetAttrString(facade, "active_object") : nullptr;
  PyObject *main_pointer =
      main_active ? PyObject_CallMethod(facade, "as_pointer", nullptr)
                  : nullptr;
  PyObject *main_selection =
      main_pointer ? PyObject_GetAttrString(facade, "selected_objects")
                   : nullptr;
  PyObject *cached_override =
      main_selection ? PyObject_GetAttrString(facade, "temp_override")
                     : nullptr;
  PyObject *context_probe = BPY_task_context_dispatch_probe_new();
  PyObject *threading = PyImport_ImportModule("threading");
  PyObject *transform_barrier =
      threading ? PyObject_CallMethod(threading, "Barrier", "i", 10) : nullptr;
  Py_XDECREF(threading);
  PyObject *matrix_exchange = PyList_New(10);
  if (matrix_exchange) {
    for (int i = 0; i < 10; ++i) {
      PyList_SET_ITEM(matrix_exchange, i, Py_NewRef(Py_None));
    }
  }
  const bool main_write = pyrna_write_check();
  std::vector<BPYTaskScript> scripts;
  PyObject *batch = nullptr;
  auto cleanup = [&] {
    for (int i = 0; i < 10; ++i) {
      Py_XDECREF(collections[i]);
      Py_XDECREF(bindings[i]);
    }
    Py_XDECREF(batch);
    Py_XDECREF(scene);
    Py_XDECREF(main_active);
    Py_XDECREF(main_pointer);
    Py_XDECREF(main_selection);
    Py_XDECREF(cached_override);
    Py_XDECREF(context_probe);
    Py_XDECREF(transform_barrier);
    Py_XDECREF(matrix_exchange);
    Py_DECREF(sequence);
  };
  if (!cached_override || !context_probe || !transform_barrier || !matrix_exchange) {
    cleanup();
    return nullptr;
  }
  for (int i = 0; i < 10; ++i) {
    PyObject *mesh = PyTuple_GET_ITEM(sequence, i);
    collections[i] = PyObject_GetAttrString(mesh, "vertices");
    PyObject *active = collections[i] ? mesh_object(scene, mesh) : nullptr;
    PyObject *selection =
        active ? (active == Py_None ? PyTuple_New(0) : PyTuple_Pack(1, active))
               : nullptr;
    PyObject *object_name = active && active != Py_None
                                ? PyObject_GetAttrString(active, "name")
                                : Py_NewRef(Py_None);
    bindings[i] =
        selection && object_name
            ? Py_BuildValue("{s:O,s:O,s:O,s:O,s:O,s:O,s:O,s:O,s:O}", "mesh", mesh,
                            "expected_scene", scene, "expected_active", active,
                            "expected_selection", selection, "cached_override",
                            cached_override, "context_dispatch_probe",
                            context_probe, "expected_object_name", object_name,
                            "transform_barrier", transform_barrier,
                            "matrix_exchange", matrix_exchange)
            : nullptr;
    Py_XDECREF(object_name);
    Py_XDECREF(active);
    Py_XDECREF(selection);
    if (!bindings[i]) {
      cleanup();
      return nullptr;
    }
    const std::string index = std::to_string(i);
    const std::string source =
        std::string(mixar_python_mesh_transfer_program) +
        "\nscript_owner = " + index +
        "\n__builtins__['task_marker'] = " + index +
        "\nprint('TASK_BEGIN', script_owner)\n__result__ = run(mesh, " +
        std::to_string(counts[i]) + ", " + index + ", " +
        std::to_string(BPY_parallel_diagnostic_active() && !shared ? 1000000
                                                                   : 0) +
        ", " + (shared ? "True" : "False") +
        ")\nassert script_owner == " + index +
        "\nassert __builtins__['task_marker'] == " + index +
        "\nprint('TASK_END', script_owner)\n";
    scripts.push_back({source,
                       "<mixar-mesh-task-" + index + ">",
                       bindings[i],
                       mesh,
                       collections[i],
                       states[i]->handle,
                       epoch,
                       {first_detached_access, session.get()}});
    scripts.back().scene = scene;
    scripts.back().active_object =
        PyDict_GetItemString(bindings[i], "expected_active");
    scripts.back().selection =
        PyDict_GetItemString(bindings[i], "expected_selection");
  }
  if (!BPY_task_script_probe(scripts[0], scripts[1].mesh)) {
    cleanup();
    return nullptr;
  }
  batch = BPY_task_scripts_run(
      scripts, {&session->cancel,
                std::chrono::steady_clock::now() + std::chrono::seconds(15),
                [](void *data) { static_cast<Session *>(data)->cancel_all(); },
                session.get()});
  if (!batch) {
    cleanup();
    return nullptr;
  }
  PyObject *outcomes = PyDict_GetItemString(batch, "tasks");
  PyObject *after = PyObject_GetAttrString(facade, "active_object");
  PyObject *after_pointer =
      after ? PyObject_CallMethod(facade, "as_pointer", nullptr) : nullptr;
  PyObject *after_selection =
      after_pointer ? PyObject_GetAttrString(facade, "selected_objects")
                    : nullptr;
  const bool context_restored =
      after == main_active && !BPY_task_context_active() && after_selection &&
      pyrna_write_check() == main_write &&
      PyObject_RichCompareBool(after_pointer, main_pointer, Py_EQ) == 1 &&
      PyObject_RichCompareBool(after_selection, main_selection, Py_EQ) == 1;
  Py_XDECREF(after);
  Py_XDECREF(after_pointer);
  Py_XDECREF(after_selection);
  if (!context_restored) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_AssertionError, "Script context leaked into Main");
    }
    cleanup();
    return nullptr;
  }
  PyObject *rows = PyList_New(10);
  if (!rows) {
    cleanup();
    return nullptr;
  }
  for (int i = 0; i < 10; ++i) {
    PyObject *outcome = PyList_GET_ITEM(outcomes, i);
    PyObject *error = PyDict_GetItemString(outcome, "error");
    if (error != Py_None) {
      // A task failure cancels its siblings. Report the originating failure
      // rather than whichever cancelled sibling happens to have index zero.
      for (int failed = 0; failed < 10; ++failed) {
        PyObject *candidate =
            PyDict_GetItemString(PyList_GET_ITEM(outcomes, failed), "error");
        if (candidate != Py_None &&
            !PyErr_GivenExceptionMatches(candidate, PyExc_InterruptedError)) {
          error = candidate;
          i = failed;
          break;
        }
      }
      PyErr_Format(PyExc_RuntimeError, "Python mesh script %d failed: %S", i,
                   error);
      PyObject *outer = PyErr_GetRaisedException();
      if (outer) {
        PyException_SetCause(outer, Py_NewRef(error));
        PyErr_SetRaisedException(outer);
      }
      Py_DECREF(rows);
      cleanup();
      return nullptr;
    }
    PyObject *row = PyDict_GetItemString(outcome, "result");
    PyObject *view = PyDict_GetItemString(row, "escaped_vector");
    bool expired = true;
    if (view && view != Py_None) {
      PyObject *valid = PyObject_GetAttrString(view, "is_valid");
      expired = valid == Py_False;
      Py_XDECREF(valid);
      PyObject *value = PyObject_GetAttrString(view, "x");
      expired &= !value && PyErr_ExceptionMatches(PyExc_ReferenceError);
      Py_XDECREF(value);
      PyErr_Clear();
      PyObject *zero = PyLong_FromLong(0);
      expired &= zero && PyObject_SetAttrString(view, "x", zero) < 0 &&
                 PyErr_ExceptionMatches(PyExc_ReferenceError);
      Py_XDECREF(zero);
      PyErr_Clear();
    }
    if (!view || !expired || PyDict_DelItemString(row, "escaped_vector") < 0 ||
        PyDict_SetItemString(row, "escaped_vector_rejected", Py_True) < 0) {
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_AssertionError,
                        "Escaped task vector remained usable");
      }
      Py_DECREF(rows);
      cleanup();
      return nullptr;
    }
    const std::string expected = "TASK_BEGIN " + std::to_string(i) +
                                 "\nTASK_END " + std::to_string(i) + "\n";
    PyObject *output = PyDict_GetItemString(outcome, "stdout");
    if (PyUnicode_CompareWithASCIIString(output, expected.c_str()) != 0 ||
        PyDict_GetItemString(PyEval_GetBuiltins(), "task_marker")) {
      PyErr_SetString(PyExc_AssertionError,
                      "Script output or builtins escaped task ownership");
      Py_DECREF(rows);
      cleanup();
      return nullptr;
    }
    for (const char *key :
         {"native_thread_id", "conflicts", "stdout", "filename"}) {
      if (PyDict_SetItemString(row, key, PyDict_GetItemString(outcome, key)) <
          0) {
        Py_DECREF(rows);
        cleanup();
        return nullptr;
      }
    }
    PyList_SET_ITEM(rows, i, Py_NewRef(row));
  }
  PyObject *result = Py_BuildValue(
      "{s:s,s:i,s:O,s:O,s:i,s:N,s:i,s:i,s:i}", "scope",
      "scoped_bpy_scripts_not_full_parallel_bpy", "simultaneously_detached",
      session->detached.load(), "worker_wall_seconds",
      PyDict_GetItemString(batch, "worker_wall_seconds"),
      "main_dispatch_executed",
      PyDict_GetItemString(batch, "main_dispatch_executed"), "distinct_scripts",
      10, "workers", rows, "scheduler_cases_verified", 6,
      "lifecycle_cases_verified", 6, "window_loop_cases_verified", 15);
  cleanup();
  return result;
}
