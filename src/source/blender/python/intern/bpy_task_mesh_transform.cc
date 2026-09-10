/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../mathutils/mathutils.hh"
#include "../mathutils/mathutils_task_matrix.hh"
#include "bpy_task_mesh_transfer.hh"
#include <cmath>
#include <cstring>
#include <limits>

namespace {
PyObject *row_snapshot(PyObject *input) {
  if (!PyTuple_CheckExact(input) && !PyList_CheckExact(input)) {
    PyErr_SetString(PyExc_TypeError,
                    "Task matrix requires exact list/tuple rows");
    return nullptr;
  }
  PyObject *row = PySequence_Tuple(input);
  if (row && PyTuple_GET_SIZE(row) != 4) {
    Py_DECREF(row);
    PyErr_SetString(PyExc_ValueError,
                    "Task matrix must have four rows and four columns");
    return nullptr;
  }
  return row;
}
bool matrix_snapshot(PyObject *input, std::array<float, 16> &matrix) {
  if (Py_TYPE(input) == &matrix_Type) {
    auto *value = reinterpret_cast<MatrixObject *>(input);
    auto *base = reinterpret_cast<BaseMathObject *>(input);
    if (!Mathutils_task_matrix_owned(base)) {
      PyErr_SetString(PyExc_TypeError,
                      "Mesh.transform requires a script-owned Matrix");
      return false;
    }
    if (Mathutils_task_matrix_require(base) < 0) {
      return false;
    }
    if (value->row_num != 4 || value->col_num != 4) {
      PyErr_SetString(PyExc_ValueError, "Mesh.transform requires a 4x4 Matrix");
      return false;
    }
    for (int i = 0; i < 16; ++i) {
      if (!std::isfinite(value->matrix[i])) {
        PyErr_SetString(PyExc_ValueError,
                        "Task matrix values must fit finite float32");
        return false;
      }
    }
    std::memcpy(matrix.data(), value->matrix, sizeof(float) * 16);
    return true;
  }
  PyObject *rows = row_snapshot(input);
  if (!rows) {
    return false;
  }
  bool valid = true;
  for (int row = 0; valid && row < 4; ++row) {
    PyObject *values = row_snapshot(PyTuple_GET_ITEM(rows, row));
    if (!values) {
      valid = false;
      break;
    }
    for (int col = 0; col < 4; ++col) {
      PyObject *value = PyTuple_GET_ITEM(values, col);
      if (!PyLong_CheckExact(value) && !PyFloat_CheckExact(value)) {
        PyErr_SetString(PyExc_TypeError,
                        "Task matrix values must be exact numbers");
        valid = false;
        break;
      }
      const double number = PyFloat_AsDouble(value);
      if (PyErr_Occurred()) {
        valid = false;
        break;
      }
      if (!std::isfinite(number) ||
          std::abs(number) > std::numeric_limits<float>::max()) {
        PyErr_SetString(PyExc_ValueError,
                        "Task matrix values must fit finite float32");
        valid = false;
        break;
      }
      // Python sequences are rows; Blender matrices store consecutive columns.
      matrix[col * 4 + row] = float(number);
    }
    Py_DECREF(values);
  }
  Py_DECREF(rows);
  return valid;
}
} // namespace

PyObject *
BPY_task_mesh_transform_call(PyObject *const *args, size_t nargsf,
                             PyObject *kwnames,
                             blender::mixar::parallel::NativeHandle handle,
                             uint64_t epoch, BPYTaskConflictWait waiting) {
  const Py_ssize_t positional = PyVectorcall_NARGS(nargsf);
  if (positional > 2) {
    PyErr_SetString(PyExc_TypeError,
                    "Mesh.transform accepts matrix and shape_keys");
    return nullptr;
  }
  PyObject *matrix = positional > 0 ? args[0] : nullptr;
  PyObject *keys = positional > 1 ? args[1] : nullptr;
  const Py_ssize_t count = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
  for (Py_ssize_t i = 0; i < count; ++i) {
    PyObject *name = PyTuple_GET_ITEM(kwnames, i);
    PyObject **slot = nullptr;
    if (PyUnicode_CompareWithASCIIString(name, "matrix") == 0) {
      slot = &matrix;
    } else if (PyUnicode_CompareWithASCIIString(name, "shape_keys") == 0) {
      slot = &keys;
    }
    if (!slot || *slot) {
      PyErr_SetString(PyExc_TypeError,
                      "Unknown or duplicate Mesh.transform argument");
      return nullptr;
    }
    *slot = args[positional + i];
  }
  if (!matrix || (keys && keys != Py_False)) {
    PyErr_SetString(PyExc_TypeError,
                    "Task Mesh.transform requires matrix and shape_keys=False");
    return nullptr;
  }
  std::array<float, 16> values;
  return matrix_snapshot(matrix, values)
             ? BPY_task_mesh_transform(handle, epoch, values, waiting)
             : nullptr;
}
