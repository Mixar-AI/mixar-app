/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_task_context_dispatch.hh"
#include "bpy_task_mesh_transfer.hh"

#include <cmath>
#include <limits>
#include <new>
#include <set>

namespace {
constexpr Py_ssize_t max_items = 100000;
constexpr Py_ssize_t max_corners = 1000000;

/* Exact list conversion takes a CPython-owned snapshot; tuples are immutable.
 * Reject custom iteration before it can invoke unclassified Python behavior. */
PyObject *sequence_snapshot(PyObject *object) {
  if (!PyList_CheckExact(object) && !PyTuple_CheckExact(object)) {
    PyErr_SetString(PyExc_TypeError,
                    "Geometry requires built-in lists or tuples");
    return nullptr;
  }
  PyObject *tuple = PySequence_Tuple(object);
  if (tuple && PyTuple_GET_SIZE(tuple) > max_items) {
    Py_DECREF(tuple);
    PyErr_SetString(PyExc_ValueError, "Geometry exceeds the item limit");
    return nullptr;
  }
  return tuple;
}

/* Own a deep immutable copy, with no RNA/native access during conversion. */
PyObject *snapshot_rows(PyObject *object, int kind, Py_ssize_t vertex_count) {
  PyObject *rows = sequence_snapshot(object);
  if (!rows) {
    return nullptr;
  }
  PyObject *output = PyTuple_New(PyTuple_GET_SIZE(rows));
  Py_ssize_t corners = 0;
  for (Py_ssize_t i = 0; output && i < PyTuple_GET_SIZE(rows); ++i) {
    PyObject *row = sequence_snapshot(PyTuple_GET_ITEM(rows, i));
    if (!row) {
      Py_CLEAR(output);
      break;
    }
    const Py_ssize_t size = PyTuple_GET_SIZE(row);
    corners += size;
    if ((kind == 0 && size != 3) || (kind == 1 && size != 2) ||
        (kind == 2 && size < 3) || corners > max_corners) {
      Py_DECREF(row);
      Py_CLEAR(output);
      PyErr_SetString(PyExc_ValueError,
                      "Invalid or excessive geometry row size");
      break;
    }
    PyObject *copy = PyTuple_New(size);
    std::set<long> indices;
    for (Py_ssize_t j = 0; copy && j < size; ++j) {
      PyObject *value = PyTuple_GET_ITEM(row, j);
      PyObject *converted = nullptr;
      if (kind == 0) {
        if (!PyFloat_CheckExact(value) && !PyLong_CheckExact(value)) {
          PyErr_SetString(PyExc_TypeError, "Coordinates require exact numbers");
        } else {
          const double number = PyFloat_AsDouble(value);
          if (!PyErr_Occurred()) {
            if (std::isfinite(number) &&
                std::abs(number) <= std::numeric_limits<float>::max()) {
              converted = PyFloat_FromDouble(number);
            } else {
              PyErr_SetString(PyExc_ValueError,
                              "Coordinate is outside finite float range");
            }
          }
        }
      } else if (!PyLong_CheckExact(value)) {
        PyErr_SetString(PyExc_TypeError,
                        "Topology requires exact integer indices");
      } else {
        const long index = PyLong_AsLong(value);
        if (!PyErr_Occurred()) {
          try {
            if (index >= 0 && index < vertex_count &&
                indices.insert(index).second) {
              converted = PyLong_FromLong(index);
            } else {
              PyErr_SetString(PyExc_ValueError,
                              "Topology index is invalid or repeated");
            }
          } catch (const std::bad_alloc &) {
            PyErr_NoMemory();
          }
        }
      }
      if (!converted) {
        Py_CLEAR(copy);
        break;
      }
      PyTuple_SET_ITEM(copy, j, converted);
    }
    Py_DECREF(row);
    if (!copy) {
      Py_CLEAR(output);
      break;
    }
    PyTuple_SET_ITEM(output, i, copy);
  }
  Py_DECREF(rows);
  return output;
}

bool empty_mesh(PyObject *mesh) {
  for (const char *name : {"vertices", "edges", "loops", "polygons"}) {
    PyObject *collection = PyObject_GetAttrString(mesh, name);
    if (!collection) {
      return false;
    }
    const Py_ssize_t count = PyObject_Length(collection);
    Py_DECREF(collection);
    if (count != 0) {
      if (count >= 0) {
        PyErr_SetString(PyExc_ValueError,
                        "Task from_pydata requires an empty mesh");
      }
      return false;
    }
  }
  PyObject *edit = PyObject_GetAttrString(mesh, "is_editmode");
  PyObject *keys = edit ? PyObject_GetAttrString(mesh, "shape_keys") : nullptr;
  const bool valid = edit == Py_False && keys == Py_None;
  Py_XDECREF(edit);
  Py_XDECREF(keys);
  if (!valid && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_ValueError,
                    "Task topology excludes edit mode and shape keys");
  }
  return valid;
}
} // namespace

/* Hook returns False outside a controlled worker. True means the actual method
 * completed on Main; errors propagate without retrying partially executed work.
 */
PyObject *bpy_mixar_task_mesh_from_pydata(PyObject *, PyObject *args) {
  if (!BPY_task_mesh_transfer_active()) {
    Py_RETURN_FALSE;
  }
  PyObject *mesh, *vertices, *edges, *faces, *shade;
  if (!PyArg_ParseTuple(args, "OOOOO", &mesh, &vertices, &edges, &faces,
                        &shade)) {
    return nullptr;
  }
  BPYTaskMeshDispatchTarget target;
  if (!BPY_task_mesh_dispatch_target(mesh, target)) {
    return nullptr;
  }
  if (!PyBool_Check(shade)) {
    PyErr_SetString(PyExc_TypeError, "Task shading requires a boolean");
    return nullptr;
  }
  PyObject *owned_vertices = nullptr, *owned_edges = nullptr,
           *owned_faces = nullptr;
  PyObject *result = nullptr;
  try {
    owned_vertices = snapshot_rows(vertices, 0, 0);
    if (owned_vertices) {
      const Py_ssize_t count = PyTuple_GET_SIZE(owned_vertices);
      owned_edges = snapshot_rows(edges, 1, count);
      if (owned_edges) {
        owned_faces = snapshot_rows(faces, 2, count);
      }
    }
    if (owned_faces) {
      result = BPY_task_context_dispatch(
          *target.dispatcher, target.epoch, target.handle,
          [mesh, owned_vertices, owned_edges, owned_faces,
           shade]() -> PyObject * {
            if (!empty_mesh(mesh)) {
              return nullptr;
            }
            return PyObject_CallMethod(mesh, "from_pydata", "OOOO",
                                       owned_vertices, owned_edges, owned_faces,
                                       shade);
          },
          {mesh, owned_vertices, owned_edges, owned_faces, shade},
          target.waiting.deadline, target.waiting.cancelled,
          blender::mixar::parallel::GeometryChange);
    }
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  Py_XDECREF(owned_vertices);
  Py_XDECREF(owned_edges);
  Py_XDECREF(owned_faces);
  if (!result) {
    return nullptr;
  }
  Py_DECREF(result);
  Py_RETURN_TRUE;
}
