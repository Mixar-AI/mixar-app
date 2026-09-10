/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_object.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "DNA_object_types.h"
#include "RNA_prototypes.hh"
#include "bpy_rna.hh"
#include "bpy_task_context_dispatch.hh"
#include "bpy_task_copy.hh"
#include "bpy_task_vector.hh"
#include <cmath>
#include <cstring>
#include <limits>

namespace {
thread_local BPYTaskObjectScope *current = nullptr;

PyObject *coordinates(PyObject *value) {
  if (!value || (!PyList_CheckExact(value) && !PyTuple_CheckExact(value))) {
    PyErr_SetString(PyExc_TypeError,
                    "Task transform requires a built-in list or tuple");
    return nullptr;
  }
  PyObject *input = PySequence_Tuple(value);
  if (!input) {
    return nullptr;
  }
  if (PyTuple_GET_SIZE(input) != 3) {
    Py_DECREF(input);
    PyErr_SetString(PyExc_ValueError,
                    "Task transform requires three coordinates");
    return nullptr;
  }
  PyObject *output = PyTuple_New(3);
  for (int i = 0; output && i < 3; ++i) {
    PyObject *item = PyTuple_GET_ITEM(input, i);
    if (!PyLong_CheckExact(item) && !PyFloat_CheckExact(item)) {
      PyErr_SetString(PyExc_TypeError, "Task transform requires exact numbers");
      Py_CLEAR(output);
      break;
    }
    const double number = PyFloat_AsDouble(item);
    if (PyErr_Occurred() || !std::isfinite(number) ||
        std::abs(number) > std::numeric_limits<float>::max()) {
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_ValueError,
                        "Task coordinate is outside finite float range");
      }
      Py_CLEAR(output);
      break;
    }
    PyObject *copy = PyFloat_FromDouble(number);
    if (!copy) {
      Py_CLEAR(output);
      break;
    }
    PyTuple_SET_ITEM(output, i, copy);
  }
  Py_DECREF(input);
  return output;
}
} // namespace

BPYTaskObjectRoot::~BPYTaskObjectRoot() {
  PyObject *error = PyErr_GetRaisedException();
  Py_XDECREF(object);
  Py_XDECREF(mesh);
  Py_XDECREF(view_type);
  PyErr_SetRaisedException(error);
}

std::unique_ptr<BPYTaskObjectRoot>
BPY_task_object_prepare(PyObject *object, PyObject *mesh,
                        blender::mixar::parallel::NativeHandle mesh_handle,
                        uint64_t epoch) {
  if (!BLI_thread_is_main() ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned() ||
      BKE_mixar_task_access_registry().snapshot().epoch != epoch) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Object preparation requires Main and a live epoch");
    return nullptr;
  }
  const PointerRNA *object_ptr = pyrna_struct_as_ptr(object, &RNA_Object);
  const PointerRNA *mesh_ptr =
      object_ptr ? pyrna_struct_as_ptr(mesh, &RNA_Mesh) : nullptr;
  if (!mesh_ptr) {
    return nullptr;
  }
  auto *native = static_cast<Object *>(object_ptr->data);
  ID *object_id = object_ptr->owner_id;
  ID *mesh_id = mesh_ptr->owner_id;
  if (!object_id || object_ptr->data != object_id || !mesh_id ||
      mesh_ptr->data != mesh_id || native->data != mesh_id ||
      BKE_libblock_find_session_uid(G_MAIN, object_id->session_uid) !=
          object_id ||
      BKE_libblock_find_session_uid(G_MAIN, mesh_id->session_uid) != mesh_id ||
      BKE_mixar_task_publish(*mesh_id).resource != mesh_handle.resource) {
    PyErr_SetString(PyExc_ValueError,
                    "Assigned Object must own the declared Main Mesh");
    return nullptr;
  }
  const auto handle = BKE_mixar_task_publish(*object_id);
  if (!handle) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Could not publish task Object identity");
    return nullptr;
  }
  auto root = std::make_unique<BPYTaskObjectRoot>();
  root->object = Py_NewRef(object);
  root->mesh = Py_NewRef(mesh);
  root->handle = handle;
  root->epoch = epoch;
  if (!BPY_task_vector_prepare(*root)) {
    return nullptr;
  }
  return root;
}

BPYTaskObjectScope::BPYTaskObjectScope(const BPYTaskObjectRoot *root,
                                       BPYTaskMainDispatcher &dispatcher,
                                       BPYTaskConflictWait waiting)
    : root_(root), dispatcher_(dispatcher), waiting_(waiting),
      previous_(current) {
  current = this;
}
BPYTaskObjectScope::~BPYTaskObjectScope() {
  BLI_assert(current == this);
  current = previous_;
}
BPYTaskObjectScope *BPYTaskObjectScope::find(PyObject *self) {
  for (auto *scope = current; scope; scope = scope->previous_) {
    if (scope->root_ && self == scope->root_->object) {
      return scope;
    }
  }
  return nullptr;
}
bool BPY_task_object_matches(PyObject *self) {
  return BPYTaskObjectScope::find(self) != nullptr;
}

bool BPY_task_object_view_target(PyObject *object, PyObject *type,
                                 BPYTaskObjectViewTarget &target) {
  auto *scope = BPYTaskObjectScope::find(object);
  if (!scope || (type && type != scope->root_->view_type)) {
    return false;
  }
  auto &registry = BKE_mixar_task_access_registry();
  if (registry.snapshot().epoch != scope->root_->epoch ||
      !registry.contains_handle(scope->root_->handle)) {
    return false;
  }
  target = {scope->root_, &scope->dispatcher_, scope->waiting_};
  return true;
}

PyObject *BPY_task_object_getattro(PyObject *self, PyObject *pyname) {
  auto *scope = BPYTaskObjectScope::find(self);
  if (!scope) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Object is outside the declared task scope");
    return nullptr;
  }
  const char *name = PyUnicode_AsUTF8(pyname);
  if (!name) {
    return nullptr;
  }
  if (std::strcmp(name, "__class__") == 0) {
    return Py_NewRef(reinterpret_cast<PyObject *>(Py_TYPE(self)));
  }
  if (std::strcmp(name, "copy") == 0) {
    return BPY_task_id_copy_method(self, scope->root_->view_type, true);
  }
  if (std::strcmp(name, "location") == 0 || std::strcmp(name, "scale") == 0 ||
      std::strcmp(name, "rotation_euler") == 0) {
    return BPY_task_vector_new(self, pyname);
  }
  const bool data = std::strcmp(name, "data") == 0;
  if (!data && std::strcmp(name, "name") != 0) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Object attribute is not admitted in this task scope");
    return nullptr;
  }
  PyObject *mesh = scope->root_->mesh;
  try {
    return BPY_task_context_dispatch(
        scope->dispatcher_, scope->root_->epoch, scope->root_->handle,
        [self, mesh, data]() -> PyObject * {
          PyObject *value =
              PyObject_GetAttrString(self, data ? "data" : "name");
          if (!value || !data) {
            return value;
          }
          // Validate both wrappers on Main before comparing native identity;
          // do not run a Python equality override or compare invalid RNA slots.
          const PointerRNA *actual = pyrna_struct_as_ptr(value, &RNA_Mesh);
          const PointerRNA *expected =
              actual ? pyrna_struct_as_ptr(mesh, &RNA_Mesh) : nullptr;
          const bool matches = actual && expected &&
                               actual->data == expected->data &&
                               actual->owner_id == expected->owner_id;
          Py_DECREF(value);
          if (!matches) {
            if (!PyErr_Occurred()) {
              PyErr_SetString(PyExc_ReferenceError,
                              "Task Object's Mesh binding changed");
            }
            return nullptr;
          }
          return Py_NewRef(mesh);
        },
        {self, mesh}, scope->waiting_.deadline, scope->waiting_.cancelled);
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
}

int BPY_task_object_setattro(PyObject *self, PyObject *pyname,
                             PyObject *value) {
  auto *scope = BPYTaskObjectScope::find(self);
  if (!scope) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Object is outside the declared task scope");
    return -1;
  }
  const char *name = PyUnicode_AsUTF8(pyname);
  if (!name) {
    return -1;
  }
  if (!value || (std::strcmp(name, "location") != 0 &&
                 std::strcmp(name, "rotation_euler") != 0 &&
                 std::strcmp(name, "scale") != 0)) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Object assignment is not admitted in this task scope");
    return -1;
  }
  PyObject *owned = nullptr;
  const int coerced = BPY_task_vector_coerce(self, pyname, value, &owned);
  if (coerced != 0) {
    return coerced == 1 ? 0 : -1;
  }
  if (!owned) {
    owned = coordinates(value);
  }
  if (!owned) {
    return -1;
  }
  PyObject *result = nullptr;
  try {
    result = BPY_task_context_dispatch(
        scope->dispatcher_, scope->root_->epoch, scope->root_->handle,
        [self, pyname, owned]() -> PyObject * {
          if (PyObject_SetAttr(self, pyname, owned) < 0) {
            return nullptr;
          }
          Py_RETURN_NONE;
        },
        {self, pyname, owned}, scope->waiting_.deadline,
        scope->waiting_.cancelled, blender::mixar::parallel::TransformChange);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  PyObject *error = PyErr_GetRaisedException();
  Py_DECREF(owned);
  const bool success = result != nullptr;
  Py_XDECREF(result);
  PyErr_SetRaisedException(error);
  return success ? 0 : -1;
}
