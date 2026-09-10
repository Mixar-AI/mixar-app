/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_retirement_wait_probe.hh"
#include "../bpy_task_material.hh"
#include "../bpy_task_node_internal.hh"
#include "BKE_mixar_task_lifetime.hh"
#include <thread>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
using namespace blender::mixar::parallel;
struct RestoreWait {
  BPYTaskMaterialScope &scope;
  BPYTaskConflictWait previous = scope.waiting;
  ~RestoreWait() { scope.waiting = previous; }
};
bool check_error(PyObject *result, PyObject *expected, uint64_t retries) {
  const bool ok = !result && PyErr_ExceptionMatches(expected) && retries > 0;
  Py_XDECREF(result);
  if (ok) { PyErr_Clear(); }
  else {
    PyErr_SetString(PyExc_AssertionError,
                    "Retirement refusal did not wait for timeout or cancellation");
  }
  return ok;
}
PyObject *probe(PyObject *, PyObject *args) {
  PyObject *mesh, *material, *socket;
  if (!PyArg_ParseTuple(args, "OOO", &mesh, &material, &socket)) { return nullptr; }
  auto *scope = BPY_task_material_scope();
  BPYTaskMeshDispatchTarget target;
  const auto *root = scope ? scope->find(material) : nullptr;
  const auto *node = BPY_task_node_find(socket);
  if (!scope || !root || !node || !BPY_task_mesh_dispatch_target(mesh, target)) {
    PyErr_SetString(PyExc_AssertionError, "Missing retirement probe task bindings");
    return nullptr;
  }
  RestoreWait restore{*scope};
  PyObject *roughness = PyObject_GetAttrString(material, "roughness");
  PyObject *scalar = roughness ? PyObject_GetAttrString(socket, "default_value") : nullptr;
  if (!scalar) { Py_XDECREF(roughness); return nullptr; }
  const std::array<float, 16> identity = {1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};
  uint64_t retries = 0;
  std::atomic<bool> cancelled = false;
  bool valid = true;
  try {
    for (int kind = 0; valid && kind < 3; ++kind) {
      auto invoke = [&] {
        if (kind == 0) {
          return BPY_task_mesh_transform(target.handle, target.epoch, identity, scope->waiting);
        }
        if (kind == 1) {
          return BPY_task_material_values(*root, "roughness", roughness, target.epoch, scope->waiting);
        }
        return BPY_task_node_values(*node, scalar);
      };
      {
        // No native pointers, pins or Main callbacks cross this diagnostic
        // scope. Every attempted leaf must fail admission while it is held.
        LifetimeDomain::Retirement held(BKE_mixar_task_lifetime_domain());
        retries = 0;
        scope->waiting = {true, Clock::now()+20ms, &cancelled, &retries};
        PyObject *result = invoke();
        valid = check_error(result, PyExc_TimeoutError, retries);
        if (!valid) { break; }
        retries = 0;
        scope->waiting.deadline = Clock::now()+2s;
        std::thread cancel([&] { std::this_thread::sleep_for(20ms); cancelled = true; });
        try { result = invoke(); }
        catch (...) { cancel.join(); throw; }
        cancel.join();
        valid = check_error(result, PyExc_InterruptedError, retries);
      }
      if (!valid) { break; }
      cancelled = false;
      scope->waiting = {true, Clock::now()+2s, &cancelled, &retries};
      PyObject *result = invoke(); // Admission recovers after retirement ends.
      valid = result != nullptr;
      Py_XDECREF(result);
    }
  } catch (...) {
    valid = false;
    PyErr_SetString(PyExc_RuntimeError, "Retirement probe native failure");
  }
  Py_DECREF(roughness);
  Py_DECREF(scalar);
  if (!valid) { return nullptr; }
  Py_RETURN_TRUE;
}
PyMethodDef method = {"retirement_wait_probe", probe, METH_VARARGS, nullptr};
} // namespace

bool BPY_task_retirement_wait_probe(const BPYTaskScript &prototype) {
  auto script = prototype;
  PyObject *bindings = PyDict_Copy(prototype.bindings);
  PyObject *callable = PyCFunction_New(&method, nullptr);
  bool valid = bindings && callable && PyDict_SetItemString(bindings, "retirement_wait", callable) == 0;
  script.bindings = bindings;
  script.filename = "<mixar-retirement-wait>";
  script.source = R"PY(
import bpy
mat = bpy.data.materials.get('__mixar_bounded_0')
value = mat.node_tree.nodes['BoundedValue'].outputs[0]
before = (tuple(tuple(v.co) for v in mesh.vertices), mat.roughness, value.default_value)
assert retirement_wait(mesh, mat, value)
after = (tuple(tuple(v.co) for v in mesh.vertices), mat.roughness, value.default_value)
assert after == before, (before, after)
__result__ = True
)PY";
  PyObject *batch = valid ? BPY_task_scripts_run({script}, {nullptr, Clock::now()+10s}) : nullptr;
  valid = batch != nullptr;
  if (batch) {
    PyObject *row = PyList_GET_ITEM(PyDict_GetItemString(batch, "tasks"), 0);
    PyObject *error = PyDict_GetItemString(row, "error");
    valid = error == Py_None && PyDict_GetItemString(row, "result") == Py_True &&
            PyDict_GetItemString(row, "publication_error") == Py_None;
    if (error != Py_None) { PyErr_SetRaisedException(Py_NewRef(error)); }
    else if (!valid) { PyErr_SetString(PyExc_AssertionError, "Retirement recovery publication failed"); }
  }
  Py_XDECREF(batch);
  Py_XDECREF(bindings);
  Py_XDECREF(callable);
  return valid;
}
