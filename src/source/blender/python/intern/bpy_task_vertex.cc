/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_vertex.hh"
#include "../mathutils/mathutils.hh"
#include "BLI_threads.h"
#include "bpy_task_mesh_access.hh"
#include <cmath>
#include <cstring>

namespace {
struct Vertex {
  PyObject_HEAD PyObject *mesh, *token;
  int64_t index;
  float baseline[3];
  bool read, iterator, exhausted;
};
unsigned char callback_id;
bool registered = false;
int traverse(Vertex *self, visitproc visit, void *arg) {
  Py_VISIT(self->mesh);
  Py_VISIT(self->token);
  return 0;
}
int clear(Vertex *self) {
  Py_CLEAR(self->mesh);
  Py_CLEAR(self->token);
  return 0;
}
void dealloc(Vertex *self) {
  PyTypeObject *type = Py_TYPE(self);
  PyObject_GC_UnTrack(self);
  clear(self);
  type->tp_free(self);
  Py_DECREF(type);
}
bool target(Vertex *self, BPYTaskMeshDispatchTarget &out, bool error = true) {
  if (self->mesh && self->token &&
      BPY_task_mesh_vertex_target(self->mesh, self->token, out)) {
    return true;
  }
  if (error) {
    PyErr_SetString(PyExc_ReferenceError,
                    "Vertex is outside its owning script scope");
  }
  return false;
}
bool transfer(Vertex *self, float values[3], bool write, bool compare,
              int component) {
  BPYTaskMeshDispatchTarget out;
  if (!target(self, out)) {
    return false;
  }
  if (write) {
    for (int i = 0; i < 3; ++i) {
      if ((component == -1 || component == i) && !std::isfinite(values[i])) {
        PyErr_SetString(PyExc_ValueError, "Vertex requires finite coordinates");
        return false;
      }
    }
  }
  blender::float3 copy =
      write ? blender::float3(values) : blender::float3(0.0f);
  const blender::float3 baseline(self->baseline);
  bool index_valid = false, snapshot_match = false;
  int64_t index = self->index;
  if (!BPY_task_mesh_detached({}, out.waiting, [&] {
        return BKE_mixar_task_mesh_vertex(out.handle, out.epoch, index, copy,
                                          write, compare, baseline, component,
                                          index_valid, snapshot_match);
      })) {
    return false;
  }
  if (!index_valid) {
    PyErr_SetString(PyExc_IndexError, "Mesh vertex index is out of range");
    return false;
  }
  if (!snapshot_match) {
    PyErr_SetString(PyExc_BlockingIOError,
                    "Vertex coordinates changed since the last read");
    return false;
  }
  self->index = index;
  std::memcpy(values, &copy, sizeof(self->baseline));
  std::memcpy(self->baseline, &copy, sizeof(self->baseline));
  self->read = true;
  return true;
}
int check(BaseMathObject *self) {
  auto *owner = reinterpret_cast<Vertex *>(self->cb_user);
  BPYTaskMeshDispatchTarget out;
  return owner && target(owner, out, false) ? 0 : -1;
}
int get(BaseMathObject *self, int) {
  return transfer(reinterpret_cast<Vertex *>(self->cb_user), self->data, false,
                  false, -1)
             ? 0
             : -1;
}
int update(BaseMathObject *self, int component) {
  auto *owner = reinterpret_cast<Vertex *>(self->cb_user);
  if (!owner->read) {
    PyErr_SetString(PyExc_RuntimeError, "Vertex vector has no read snapshot");
    return -1;
  }
  return transfer(owner, self->data, true, true, component) ? 0 : -1;
}
int set(BaseMathObject *self, int) { return update(self, -1); }
int get_index(BaseMathObject *self, int, int) { return get(self, 0); }
int set_index(BaseMathObject *self, int, int index) {
  return update(self, index);
}
Mathutils_Callback callbacks = {check, get, set, get_index, set_index};
Vertex *allocate(PyObject *mesh, PyObject *token, int64_t index) {
  auto *type = reinterpret_cast<PyTypeObject *>(token);
  auto *self = reinterpret_cast<Vertex *>(type->tp_alloc(type, 0));
  if (self) {
    self->mesh = Py_NewRef(mesh);
    self->token = Py_NewRef(token);
    self->index = index;
  }
  return self;
}
PyObject *getattro(Vertex *self, PyObject *name) {
  BPYTaskMeshDispatchTarget out;
  if (!target(self, out)) {
    return nullptr;
  }
  if (self->iterator) {
    PyErr_SetString(PyExc_AttributeError,
                    "Task vertex iterator has no public attributes");
    return nullptr;
  }
  const char *text = PyUnicode_AsUTF8(name);
  if (!text) {
    return nullptr;
  }
  if (std::strcmp(text, "index") == 0) {
    return PyLong_FromLongLong(self->index);
  }
  if (std::strcmp(text, "__class__") == 0) {
    return Py_NewRef(reinterpret_cast<PyObject *>(Py_TYPE(self)));
  }
  if (std::strcmp(text, "co") != 0) {
    PyErr_SetString(PyExc_AttributeError,
                    "Task vertices expose only index and co");
    return nullptr;
  }
  // Each Vector needs its own baseline, even when two views share one vertex.
  Vertex *owner = allocate(self->mesh, self->token, self->index);
  if (!owner) {
    return nullptr;
  }
  PyObject *view = Vector_CreatePyObject_cb(reinterpret_cast<PyObject *>(owner),
                                            3, callback_id, 0);
  Py_DECREF(owner);
  if (view) {
    reinterpret_cast<BaseMathObject *>(view)->flag |= BASE_MATH_FLAG_TASK_OWNED;
    if (get(reinterpret_cast<BaseMathObject *>(view), 0) < 0) {
      Py_CLEAR(view);
    }
  }
  return view;
}
int setattro(Vertex *self, PyObject *name, PyObject *value) {
  BPYTaskMeshDispatchTarget out;
  if (!target(self, out)) {
    return -1;
  }
  if (self->iterator || !value ||
      PyUnicode_CompareWithASCIIString(name, "co") != 0) {
    PyErr_SetString(PyExc_AttributeError,
                    "Only vertex co assignment is admitted");
    return -1;
  }
  if (Py_TYPE(value) == &vector_Type) {
    auto *view = reinterpret_cast<BaseMathObject *>(value);
    if (view->cb_user && view->cb_type == callback_id) {
      auto *owner = reinterpret_cast<Vertex *>(view->cb_user);
      if (!target(owner, out)) {
        return -1;
      }
      if (owner->mesh == self->mesh && owner->token == self->token &&
          owner->index == self->index) {
        return 0; // Augmented assignment already committed through its
                  // callback.
      }
    }
  }
  if (Py_TYPE(value) == &vector_Type) {
    auto *view = reinterpret_cast<BaseMathObject *>(value);
    if (view->flag & BASE_MATH_FLAG_TASK_OWNED) {
      if (reinterpret_cast<VectorObject *>(value)->vec_num != 3) {
        PyErr_SetString(PyExc_ValueError,
                        "Vertex co requires three coordinates");
        return -1;
      }
      if (BaseMath_ReadCallback(view) < 0) {
        return -1;
      }
      float values[3];
      std::memcpy(values, view->data, sizeof(values));
      return transfer(self, values, true, false, -1) ? 0 : -1;
    }
  }
  // Copy to an immutable tuple before callbacks; PySequence_Fast may return
  // the original list, whose backing array another Python thread can resize.
  PyObject *sequence = PySequence_Tuple(value);
  if (!sequence) {
    return -1;
  }
  float values[3] = {};
  bool valid = PyTuple_GET_SIZE(sequence) == 3;
  if (!valid) {
    PyErr_SetString(PyExc_ValueError, "Vertex co requires three coordinates");
  }
  for (int i = 0; valid && i < 3; ++i) {
    values[i] = float(PyFloat_AsDouble(PyTuple_GET_ITEM(sequence, i)));
    valid = !PyErr_Occurred();
  }
  Py_DECREF(sequence);
  return valid && transfer(self, values, true, false, -1) ? 0 : -1;
}
PyObject *iterator_self(Vertex *self) {
  BPYTaskMeshDispatchTarget out;
  if (!target(self, out)) {
    return nullptr;
  }
  if (!self->iterator) {
    PyErr_SetString(PyExc_TypeError, "A vertex is not an iterator");
    return nullptr;
  }
  return Py_NewRef(reinterpret_cast<PyObject *>(self));
}
PyObject *iterator_next(Vertex *self) {
  BPYTaskMeshDispatchTarget out;
  if (!target(self, out)) {
    return nullptr;
  }
  if (!self->iterator) {
    PyErr_SetString(PyExc_TypeError, "A vertex is not an iterator");
    return nullptr;
  }
  if (self->exhausted) {
    return nullptr;
  }
  PyObject *item = BPY_task_vertex_new(self->mesh, self->token, self->index);
  if (item) {
    ++self->index;
  } else if (PyErr_ExceptionMatches(PyExc_IndexError)) {
    PyErr_Clear();
    self->exhausted = true;
  }
  return item;
}
PyType_Slot slots[] = {
    {Py_tp_dealloc, reinterpret_cast<void *>(dealloc)},
    {Py_tp_traverse, reinterpret_cast<void *>(traverse)},
    {Py_tp_clear, reinterpret_cast<void *>(clear)},
    {Py_tp_getattro, reinterpret_cast<void *>(getattro)},
    {Py_tp_setattro, reinterpret_cast<void *>(setattro)},
    {Py_tp_iter, reinterpret_cast<void *>(iterator_self)},
    {Py_tp_iternext, reinterpret_cast<void *>(iterator_next)},
    {0, nullptr}};
PyType_Spec spec = {"_bpy.TaskMeshVertex", sizeof(Vertex), 0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC |
                        Py_TPFLAGS_DISALLOW_INSTANTIATION |
                        Py_TPFLAGS_IMMUTABLETYPE,
                    slots};
} // namespace
void BPY_task_vertex_register() {
  BLI_assert(BLI_thread_is_main());
  if (!registered) {
    callback_id = Mathutils_RegisterCallback(&callbacks);
    registered = true;
  }
}
PyObject *BPY_task_vertex_type_new() {
  BPY_task_vertex_register();
  return PyType_FromSpec(&spec);
}
PyObject *BPY_task_vertex_new(PyObject *mesh, PyObject *token,
                              Py_ssize_t index) {
  Vertex *self = allocate(mesh, token, index);
  if (!self) {
    return nullptr;
  }
  float values[3] = {};
  if (!transfer(self, values, false, false, -1)) {
    Py_DECREF(self);
    return nullptr;
  }
  return reinterpret_cast<PyObject *>(self);
}

PyObject *BPY_task_vertex_iter_new(PyObject *mesh, PyObject *token) {
  Vertex *self = allocate(mesh, token, 0);
  if (self) {
    self->iterator = true;
  }
  return reinterpret_cast<PyObject *>(self);
}
