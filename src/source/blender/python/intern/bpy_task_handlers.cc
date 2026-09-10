/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_handlers.hh"
#include "bpy_rna.hh"
#include "bpy_task_admission.hh"
#include <memory>
#include <unordered_set>

namespace {
struct Decref {
  void operator()(PyObject *value) const { Py_XDECREF(value); }
};
using Owned = std::unique_ptr<PyObject, Decref>;
void display_error() {
  Owned error(PyErr_GetRaisedException());
  if (error) {
    PyErr_DisplayException(error.get());
  }
}
PyObject *arguments(PyObject *function, PyObject *all, PyObject *single) {
  if (!PyFunction_Check(function)) {
    return all;
  }
  // Function.__code__ may be replaced by another Python thread. Keep an owned
  // code reference while inspecting its immutable argument metadata.
  Owned code(PyObject_GetAttrString(function, "__code__"));
  if (!code) {
    return nullptr;
  }
  return reinterpret_cast<PyCodeObject *>(code.get())->co_argcount == 1 ? single
                                                                        : all;
}
} // namespace

int BPY_task_handlers_reset(PyObject *list, bool all, const char *marker) {
  if (all) {
    return PyList_SetSlice(list, 0, PY_SSIZE_T_MAX, nullptr);
  }
  Owned snapshot(PyList_AsTuple(list));
  Owned key(PyUnicode_FromString(marker));
  if (!snapshot || !key) {
    return -1;
  }
  std::unordered_set<PyObject *> remove;
  try {
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(snapshot.get()); ++i) {
      PyObject *original = PyTuple_GET_ITEM(snapshot.get(), i);
      PyObject *function =
          PyMethod_Check(original) ? PyMethod_GET_FUNCTION(original) : original;
      int persistent = 0;
      if (PyFunction_Check(function)) {
        Owned dict(PyObject_GetAttrString(function, "__dict__"));
        if (!dict ||
            (persistent = PyDict_Contains(dict.get(), key.get())) < 0) {
          return -1;
        }
      }
      if (!persistent) {
        remove.insert(original);
      }
    }
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
    return -1;
  }
  int result = 0;
  // Compare identities against the current list, not stale indices. The tuple
  // keeps every removed reference alive until AFTER the list critical section,
  // so removal cannot run a callable's finalizer underneath this lock.
  Py_BEGIN_CRITICAL_SECTION(list);
  for (Py_ssize_t i = PyList_GET_SIZE(list) - 1; i >= 0; --i) {
    if (remove.find(PyList_GET_ITEM(list, i)) != remove.end() &&
        PyList_SetSlice(list, i, i + 1, nullptr) < 0) {
      result = -1;
      break;
    }
  }
  Py_END_CRITICAL_SECTION();
  return result;
}

void BPY_task_handlers_call(PyObject *list, PointerRNA **pointers, int count,
                            const char *name) {
  const auto gil = PyGILState_Ensure();
  {
    if (BPY_task_unmanaged_blocked()) {
      PyErr_SetString(
          PyExc_RuntimeError,
          "Unmanaged handler dispatch is excluded by parallel admission");
      display_error();
    } else {
      Owned callbacks(PyList_AsTuple(list));
      Owned all(PyTuple_New(2)), single(PyTuple_New(1));
      bool valid = callbacks && all && single && count >= 0 && count <= 2;
      if (!valid && !PyErr_Occurred()) {
        PyErr_SetString(PyExc_RuntimeError, "Invalid handler argument count");
      }
      for (int i = 0; valid && i < 2; ++i) {
        PyObject *value =
            i < count ? pyrna_struct_CreatePyObject_with_primitive_support(
                            pointers[i])
                      : Py_NewRef(Py_None);
        valid = value != nullptr;
        if (valid) {
          PyTuple_SET_ITEM(all.get(), i, value);
        }
      }
      if (valid) {
        PyTuple_SET_ITEM(single.get(), 0,
                         Py_NewRef(PyTuple_GET_ITEM(all.get(), 0)));
      }
      if (!valid) {
        display_error();
      } else {
        // Every handler belongs to this event's owned snapshot. Self-removal
        // and concurrent additions affect subsequent events, not this
        // traversal.
        for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(callbacks.get()); ++i) {
          PyObject *function = PyTuple_GET_ITEM(callbacks.get(), i);
          PyObject *args = arguments(function, all.get(), single.get());
          Owned result(args ? PyObject_Call(function, args, nullptr) : nullptr);
          if (!result) {
            PySys_WriteStderr("Error in bpy.app.handlers.%s[%d]:\n", name,
                              int(i));
            display_error();
          }
        }
      }
    }
  } // Python references die while attached, with no native locks retained.
  PyGILState_Release(gil);
}
