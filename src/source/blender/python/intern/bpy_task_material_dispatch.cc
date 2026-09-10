/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_context_dispatch.hh"
#include "bpy_task_creation.hh"
#include "bpy_task_material.hh"
#include <cstring>

namespace {
PyObject *dispatch(blender::mixar::parallel::NativeHandle owner,
                   std::function<PyObject *()> action,
                   std::initializer_list<PyObject *> keepalive,
                   unsigned changes = 0) {
  auto &scope = *BPY_task_material_scope();
  try {
    return BPY_task_context_dispatch(
        scope.dispatcher, scope.creation.epoch, owner, std::move(action),
        keepalive, scope.waiting.deadline, scope.waiting.cancelled, changes);
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
}
bool exact_name(PyObject *value) {
  if (!value || !PyUnicode_CheckExact(value) ||
      PyUnicode_GetLength(value) > 1024) {
    PyErr_SetString(PyExc_TypeError,
                    "Material name requires an exact bounded string");
    return false;
  }
  return true;
}
bool one_argument(PyObject *const *args, size_t nargsf, PyObject *names,
                  const char *name, PyObject *&value) {
  const auto count = PyVectorcall_NARGS(nargsf);
  const auto keywords = names ? PyTuple_GET_SIZE(names) : 0;
  if (count == 1 && keywords == 0) {
    value = args[0];
    return true;
  }
  if (count == 0 && keywords == 1 &&
      PyUnicode_CompareWithASCIIString(PyTuple_GET_ITEM(names, 0), name) == 0) {
    value = args[0];
    return true;
  }
  PyErr_SetString(PyExc_TypeError,
                  "Material operation requires one named argument");
  return false;
}
} // namespace
bool BPY_task_material_matches(PyObject *self) {
  auto *scope = BPY_task_material_scope();
  return scope &&
         (scope->creation.materials->collection == self || scope->find(self));
}
bool BPY_task_material_callable(PyObject *self) {
  auto *scope = BPY_task_material_scope();
  if (!scope) {
    return false;
  }
  auto &state = *scope->creation.materials;
  if (self == state.create || self == state.get) {
    return true;
  }
  for (size_t i = 0; i < scope->count; ++i) {
    if (scope->adopted[i]->append == self) {
      return true;
    }
  }
  return false;
}
PyObject *BPY_task_material_data() {
  auto *scope = BPY_task_material_scope();
  if (!scope) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Material data requires task admission");
    return nullptr;
  }
  return Py_NewRef(scope->creation.materials->collection);
}
PyObject *BPY_task_material_slots(PyObject *mesh) {
  auto *scope = BPY_task_material_scope();
  BPYTaskMeshDispatchTarget target{};
  if (!scope || !BPY_task_mesh_dispatch_target(mesh, target)) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_RuntimeError,
                      "Material slots require task admission");
    }
    return nullptr;
  }
  auto &state = *scope->creation.materials;
  return scope->adopt(dispatch(target.handle,
                               [&state, mesh] {
                                 PyObject *slots =
                                     PyObject_GetAttrString(mesh, "materials");
                                 PyObject *result =
                                     slots ? state.bind(slots, mesh) : nullptr;
                                 Py_XDECREF(slots);
                                 return result;
                               },
                               {mesh}));
}
PyObject *BPY_task_material_getattro(PyObject *self, PyObject *pyname) {
  auto &scope = *BPY_task_material_scope();
  auto &state = *scope.creation.materials;
  const char *name = PyUnicode_AsUTF8(pyname);
  if (!name) {
    return nullptr;
  }
  if (self == state.collection) {
    if (std::strcmp(name, "new") == 0) {
      return Py_NewRef(state.create);
    }
    if (std::strcmp(name, "get") == 0) {
      return Py_NewRef(state.get);
    }
  } else if (const auto *root = scope.find(self)) {
    if (root->slots) {
      if (std::strcmp(name, "append") == 0) {
        return Py_NewRef(root->append);
      }
    } else {
      if (std::strcmp(name, "node_tree") == 0) { return BPY_task_node_tree(*root); }
      if (std::strcmp(name, "use_nodes") == 0) {
        return dispatch(root->handle, [self] { return PyObject_GetAttrString(self, "use_nodes"); }, {self});
      }
      if (std::strcmp(name, "name") == 0) {
        return dispatch(root->handle,
                        [self] { return PyObject_GetAttrString(self, "name"); },
                        {self});
      }
      return BPY_task_material_values(*root, name, nullptr,
                                      scope.creation.epoch, scope.waiting);
    }
  }
  PyErr_SetString(PyExc_RuntimeError,
                  "Material attribute is outside the task contract");
  return nullptr;
}
int BPY_task_material_setattro(PyObject *self, PyObject *pyname,
                               PyObject *value) {
  auto &scope = *BPY_task_material_scope();
  const auto *root = scope.find(self);
  const char *name = PyUnicode_AsUTF8(pyname);
  if (!name) {
    return -1;
  }
  if (!value || !root || root->slots) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Material assignment requires an admitted Material");
    return -1;
  }
  if (std::strcmp(name, "use_nodes") == 0) {
    if (!PyBool_Check(value)) { PyErr_SetString(PyExc_TypeError, "use_nodes requires bool"); return -1; }
    PyObject *result = dispatch(root->handle, [self, value] {
      if (PyObject_SetAttrString(self, "use_nodes", value) < 0) { return static_cast<PyObject *>(nullptr); }
      return Py_NewRef(Py_None);
    }, {self, value});
    if (!result) { return -1; }
    Py_DECREF(result);
    return 0;
  }
  PyObject *result = BPY_task_material_values(
      *root, name, value, scope.creation.epoch, scope.waiting);
  if (!result) {
    return -1;
  }
  Py_DECREF(result);
  return 0;
}
PyObject *BPY_task_material_call(PyObject *self, PyObject *const *args,
                                 size_t nargsf, PyObject *names) {
  auto &scope = *BPY_task_material_scope();
  auto &state = *scope.creation.materials;
  PyObject *value = nullptr;
  if (self == state.create || self == state.get) {
    if (!one_argument(args, nargsf, names, "name", value) ||
        !exact_name(value)) {
      return nullptr;
    }
    const bool create = self == state.create;
    return scope.adopt(
        dispatch(scope.creation.scene_handle,
                 [&creation = scope.creation, &state, value, create] {
                   if (create) {
                     return state.create_material(creation, value);
                   }
                   PyObject *material = PyObject_CallOneArg(state.get, value);
                   PyObject *result = material ? state.bind(material) : nullptr;
                   Py_XDECREF(material);
                   return result;
                 },
                 {value}));
  }
  const BPYTaskMaterialRoot *slots = nullptr;
  for (size_t i = 0; i < scope.count; ++i) {
    if (scope.adopted[i]->append == self) {
      slots = scope.adopted[i];
      break;
    }
  }
  if (!slots || !one_argument(args, nargsf, names, "material", value)) {
    return nullptr;
  }
  const auto *material = scope.find(value);
  if (!material || material->slots) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Material append requires an admitted Material");
    return nullptr;
  }
  // Main dispatch drains all native leases; RNA resolves both fresh owners and
  // updates shared slot user counts/relations as one native operation.
  return dispatch(
      slots->handle, [self, value] { return PyObject_CallOneArg(self, value); },
      {self, value},
      blender::mixar::parallel::GeometryChange |
          blender::mixar::parallel::RelationsChange);
}
PyObject *BPY_task_material_item(PyObject *self, PyObject *key) {
  auto &scope = *BPY_task_material_scope();
  auto &state = *scope.creation.materials;
  auto owner = scope.creation.scene_handle;
  if (self == state.collection) {
    if (!exact_name(key)) {
      return nullptr;
    }
  } else {
    const auto *root = scope.find(self);
    if (!root || !root->slots || !PyLong_CheckExact(key)) {
      PyErr_SetString(PyExc_TypeError,
                      "Material slot index requires an exact integer");
      return nullptr;
    }
    owner = root->handle;
  }
  return scope.adopt(dispatch(owner,
                              [&state, self, key] {
                                PyObject *value = PyObject_GetItem(self, key);
                                PyObject *result =
                                    value ? state.bind(value) : nullptr;
                                Py_XDECREF(value);
                                return result;
                              },
                              {self, key}));
}
PyObject *BPY_task_material_get(PyObject *self, PyObject *args) {
  auto *scope = BPY_task_material_scope();
  if (!scope || self != scope->creation.materials->collection) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Material get requires the admitted data collection");
    return nullptr;
  }
  return BPY_task_material_call(scope->creation.materials->get,
                                PySequence_Fast_ITEMS(args),
                                size_t(PyTuple_GET_SIZE(args)), nullptr);
}
Py_ssize_t BPY_task_material_length(PyObject *self) {
  auto &scope = *BPY_task_material_scope();
  const auto *root = scope.find(self);
  if (!root || !root->slots) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Only admitted mesh material slots have task length");
    return -1;
  }
  PyObject *result =
      dispatch(root->handle,
               [self]() -> PyObject * {
                 Py_ssize_t length = PyObject_Length(self);
                 return length < 0 ? nullptr : PyLong_FromSsize_t(length);
               },
               {self});
  if (!result) {
    return -1;
  }
  const auto length = PyLong_AsSsize_t(result);
  Py_DECREF(result);
  return length;
}
