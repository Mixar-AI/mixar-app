/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_context_dispatch_probe.hh"
#include "../bpy_capi_utils.hh"
#include "../bpy_rna.hh"
#include "../bpy_task_context.hh"
#include "../bpy_task_context_dispatch.hh"
#include "../bpy_task_mesh_transfer.hh"
#include "BKE_context.hh"
#include "BLI_threads.h"
#include <stdexcept>

namespace {
bool verify_main(PyObject *scene, PyObject *object, PyObject *selection,
                 bContext *worker_context) {
  bContext *context = BPY_task_context_get();
  bool valid = BLI_thread_is_main() && BPY_task_context_active() && context &&
               context != worker_context && BPY_context_get() == context &&
               pyrna_write_check() && CTX_wm_manager(context) &&
               CTX_wm_message_bus(context) && !CTX_wm_window(context) &&
               !CTX_wm_area(context) && !CTX_wm_region(context);
  PyObject *facade = reinterpret_cast<PyObject *>(bpy_context_module);
  PyObject *actual_scene = PyObject_GetAttrString(facade, "scene");
  PyObject *actual_object = PyObject_GetAttrString(facade, "active_object");
  PyObject *actual_selection =
      PyObject_GetAttrString(facade, "selected_objects");
  valid &= actual_scene == scene && actual_object == object &&
           actual_selection && PyList_CheckExact(actual_selection) &&
           PyList_GET_SIZE(actual_selection) == PyTuple_GET_SIZE(selection);
  for (Py_ssize_t i = 0; valid && i < PyTuple_GET_SIZE(selection); ++i) {
    valid &=
        PyList_GET_ITEM(actual_selection, i) == PyTuple_GET_ITEM(selection, i);
  }
  if (valid && object != Py_None) {
    // Native context consumers and Python facade reads must select the same ID.
    valid &= CTX_data_active_object(context) ==
             reinterpret_cast<BPy_StructRNA *>(object)->ptr->data;
    PyObject *before = PyObject_GetAttrString(object, "hide_render");
    PyObject *changed = before == Py_True ? Py_False : Py_True;
    const bool wrote =
        before && PyObject_SetAttrString(object, "hide_render", changed) == 0;
    PyObject *after =
        wrote ? PyObject_GetAttrString(object, "hide_render") : nullptr;
    valid &= wrote && after == changed;
    if (before) {
      valid &= PyObject_SetAttrString(object, "hide_render", before) == 0;
    }
    Py_XDECREF(before);
    Py_XDECREF(after);
  }
  Py_XDECREF(actual_scene);
  Py_XDECREF(actual_object);
  Py_XDECREF(actual_selection);
  if (!valid && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError,
                    "Main callback lost its task context");
  }
  return valid && !PyErr_Occurred();
}

PyObject *probe(PyObject *, PyObject *args) {
  PyObject *mesh, *scene, *object, *selection;
  int mode;
  if (!PyArg_ParseTuple(args, "OOOOi", &mesh, &scene, &object, &selection,
                        &mode)) {
    return nullptr;
  }
  BPYTaskMeshDispatchTarget target;
  if (!BPY_task_mesh_dispatch_target(mesh, target)) {
    return nullptr;
  }
  if (!PyTuple_CheckExact(selection) || mode < 0 || mode > 4) {
    PyErr_SetString(PyExc_ValueError, "Invalid context diagnostic arguments");
    return nullptr;
  }
  bContext *worker_context = BPY_task_context_get();
  if (!worker_context || BLI_thread_is_main() || pyrna_write_check()) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_AssertionError,
                      "Expected a read-only worker context");
    }
    return nullptr;
  }
  std::atomic<bool> cancelled = mode == 4;
  const auto deadline =
      mode == 3 ? std::chrono::steady_clock::now() : target.waiting.deadline;
  return BPY_task_context_dispatch(
      *target.dispatcher, target.epoch, target.handle,
      [=]() -> PyObject * {
        if (mode >= 3) {
          PyErr_SetString(PyExc_AssertionError,
                          "Withdrawn context action executed");
          return nullptr;
        }
        if (!verify_main(scene, object, selection, worker_context)) {
          return nullptr;
        }
        if (mode == 1) {
          PyErr_SetString(PyExc_ValueError, "context callback Python failure");
          return nullptr;
        }
        if (mode == 2) {
          throw std::runtime_error("context callback native failure");
        }
        Py_RETURN_TRUE;
      },
      {scene, object, selection}, deadline,
      mode == 4 ? &cancelled : target.waiting.cancelled);
}
PyMethodDef method = {"context_dispatch_probe", probe, METH_VARARGS, nullptr};
} // namespace

PyObject *BPY_task_context_dispatch_probe_new() {
  return PyCFunction_New(&method, nullptr);
}
