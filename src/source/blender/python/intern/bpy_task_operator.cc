/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_creation.hh"
#include "bpy_task_mesh_transfer.hh"
#include <cmath>
#include <cstring>
#include <limits>

namespace {
PyObject *number(PyObject *value) {
  if (!PyLong_CheckExact(value) && !PyFloat_CheckExact(value)) {
    PyErr_SetString(PyExc_TypeError, "Primitive values require exact numbers");
    return nullptr;
  }
  double scalar = PyFloat_AsDouble(value);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (!std::isfinite(scalar) || std::abs(scalar) > 1e6) {
    PyErr_SetString(PyExc_ValueError,
                    "Primitive value exceeds finite task bounds");
    return nullptr;
  }
  return PyFloat_FromDouble(scalar);
}
PyObject *vector(PyObject *value) {
  if (!PyList_CheckExact(value) && !PyTuple_CheckExact(value)) {
    PyErr_SetString(PyExc_TypeError,
                    "Primitive vectors require built-in lists or tuples");
    return nullptr;
  }
  PyObject *input = PySequence_Tuple(value);
  if (!input) {
    return nullptr;
  }
  if (PyTuple_GET_SIZE(input) != 3) {
    Py_DECREF(input);
    PyErr_SetString(PyExc_ValueError,
                    "Primitive vectors require three coordinates");
    return nullptr;
  }
  PyObject *output = PyTuple_New(3);
  for (int i = 0; output && i < 3; ++i) {
    PyObject *copy = number(PyTuple_GET_ITEM(input, i));
    if (!copy) {
      Py_CLEAR(output);
      break;
    }
    PyTuple_SET_ITEM(output, i, copy);
  }
  Py_DECREF(input);
  return output;
}
PyObject *keywords(PyObject *input) {
  if (!PyDict_CheckExact(input)) {
    PyErr_SetString(PyExc_TypeError,
                    "Primitive keywords require an exact dictionary");
    return nullptr;
  }
  PyObject *snapshot = PyDict_Copy(input);
  PyObject *output = snapshot ? PyDict_New() : nullptr;
  Py_ssize_t position = 0;
  PyObject *key, *value;
  while (output && PyDict_Next(snapshot, &position, &key, &value)) {
    const char *name =
        PyUnicode_CheckExact(key) ? PyUnicode_AsUTF8(key) : nullptr;
    PyObject *copy = nullptr;
    if (name &&
        (!std::strcmp(name, "location") || !std::strcmp(name, "rotation") ||
         !std::strcmp(name, "scale"))) {
      copy = vector(value);
    } else if (name && !std::strcmp(name, "size")) {
      copy = number(value);
      if (copy && PyFloat_AS_DOUBLE(copy) <= 0) {
        Py_CLEAR(copy);
      }
    } else if (name && !std::strcmp(name, "calc_uvs") && PyBool_Check(value)) {
      copy = Py_NewRef(value);
    } else if (name && !std::strcmp(name, "enter_editmode") &&
               value == Py_False) {
      copy = Py_NewRef(value);
    } else if (name && !std::strcmp(name, "align") &&
               PyUnicode_CheckExact(value) &&
               PyUnicode_CompareWithASCIIString(value, "WORLD") == 0) {
      copy = Py_NewRef(value);
    }
    if (!copy && !PyErr_Occurred()) {
      PyErr_SetString(PyExc_ValueError,
                      "Primitive keyword or value is not admitted");
    }
    if (!copy || PyDict_SetItem(output, key, copy) < 0) {
      Py_CLEAR(output);
    }
    Py_XDECREF(copy);
  }
  Py_XDECREF(snapshot);
  if (output && PyDict_SetItemString(output, "enter_editmode", Py_False) < 0) {
    Py_CLEAR(output);
  }
  if (output) {
    PyObject *world = PyUnicode_FromString("WORLD");
    if (!world || PyDict_SetItemString(output, "align", world) < 0) {
      Py_CLEAR(output);
    }
    Py_XDECREF(world);
  }
  return output;
}
} // namespace
PyObject *bpy_mixar_task_operator_call(PyObject *, PyObject *args) {
  if (!BPY_task_mesh_transfer_active()) {
    Py_RETURN_NONE;
  }
  PyObject *opname, *positional, *kwargs;
  if (!PyArg_ParseTuple(args, "OOO", &opname, &positional, &kwargs)) {
    return nullptr;
  }
  const char *name = nullptr;
  if (PyUnicode_CheckExact(opname)) {
    if (PyUnicode_CompareWithASCIIString(opname, "mesh.primitive_cube_add") ==
        0) {
      name = "mesh.primitive_cube_add";
    } else if (PyUnicode_CompareWithASCIIString(
                   opname, "mesh.primitive_plane_add") == 0) {
      name = "mesh.primitive_plane_add";
    }
  }
  if (!name) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Operator is not admitted in this worker scope");
    return nullptr;
  }
  if (!PyTuple_CheckExact(positional) || PyTuple_GET_SIZE(positional) > 2 ||
      (PyTuple_GET_SIZE(positional) > 0 &&
       (!PyUnicode_CheckExact(PyTuple_GET_ITEM(positional, 0)) ||
        PyUnicode_CompareWithASCIIString(PyTuple_GET_ITEM(positional, 0),
                                         "EXEC_DEFAULT") != 0)) ||
      (PyTuple_GET_SIZE(positional) == 2 &&
       PyTuple_GET_ITEM(positional, 1) != Py_False)) {
    PyErr_SetString(PyExc_TypeError,
                    "Task primitives require EXEC_DEFAULT without undo");
    return nullptr;
  }
  PyObject *owned = keywords(kwargs);
  if (!owned) {
    return nullptr;
  }
  PyObject *result = nullptr;
  try {
    result = BPY_task_primitive_call(name, owned);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  Py_DECREF(owned);
  return result;
}
