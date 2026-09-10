/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BLI_assert.h"
#include "bpy_task_context.hh"
#include "bpy_task_context_dispatch.hh"
#include "bpy_task_creation.hh"
#include "bpy_task_vertex.hh"
#include <array>
#include <cstring>

namespace {
thread_local BPYTaskCreationScope *current = nullptr;
// Parse only fixed named arguments, retaining exact immutable string inputs.
// No RNA conversion or Python callbacks are allowed during worker admission.
bool parse(PyObject *const *args, size_t nargsf, PyObject *names,
           const char *first, const char *second,
           std::array<PyObject *, 2> &values) {
  const Py_ssize_t count = PyVectorcall_NARGS(nargsf);
  const int required = second ? 2 : 1;
  if (count > required) {
    PyErr_SetString(PyExc_TypeError, "Too many creation arguments");
    return false;
  }
  for (Py_ssize_t i = 0; i < count; ++i) {
    values[i] = args[i];
  }
  for (Py_ssize_t i = 0; names && i < PyTuple_GET_SIZE(names); ++i) {
    const char *key = PyUnicode_AsUTF8(PyTuple_GET_ITEM(names, i));
    if (!key) {
      return false;
    }
    const int index = std::strcmp(key, first) == 0              ? 0
                      : second && std::strcmp(key, second) == 0 ? 1
                                                                : -1;
    if (index < 0 || values[index]) {
      PyErr_SetString(PyExc_TypeError,
                      "Unexpected or duplicate creation argument");
      return false;
    }
    values[index] = args[count + i];
  }
  if (!values[0] || (second && !values[1])) {
    PyErr_SetString(PyExc_TypeError, "Missing creation argument");
    return false;
  }
  return true;
}
} // namespace
BPYTaskCreationScope::BPYTaskCreationScope(BPYTaskCreation *state,
                                           BPYTaskMainDispatcher &dispatcher,
                                           BPYTaskConflictWait waiting,
                                           BPYTaskNativeCheckpoint checkpoint)
    : state_(state), dispatcher_(dispatcher), waiting_(waiting),
      checkpoint_(checkpoint), previous_(current) {
  // Trusted mesh-only tasks can deliberately omit creation admission. They
  // must not install a material scope around a nonexistent creation record.
  if (state && state->materials) {
    materials_.emplace(*state, dispatcher, waiting);
  }
  current = this;
}
BPYTaskCreationScope::~BPYTaskCreationScope() {
  BLI_assert(current == this);
  current = previous_;
}
bool BPY_task_creation_matches(PyObject *self) {
  auto *state = current ? current->state_ : nullptr;
  return state && (self == state->data || self == state->scene ||
                   self == state->master || self == state->meshes ||
                   self == state->objects || self == state->links);
}
PyObject *BPY_task_creation_getattro(PyObject *self, PyObject *pyname) {
  auto &state = *current->state_;
  const char *name = PyUnicode_AsUTF8(pyname);
  if (!name) {
    return nullptr;
  }
  if (self == state.data && std::strcmp(name, "materials") == 0) {
    return BPY_task_material_data();
  }
  struct Mapping {
    PyObject *owner;
    const char *name;
    PyObject *value;
  };
  const Mapping mappings[] = {{state.data, "meshes", state.meshes},
                              {state.data, "objects", state.objects},
                              {state.scene, "collection", state.master},
                              {state.master, "objects", state.links},
                              {state.meshes, "new", state.new_mesh},
                              {state.objects, "new", state.new_object},
                              {state.links, "link", state.link}};
  for (const auto &entry : mappings) {
    if (self == entry.owner && std::strcmp(name, entry.name) == 0) {
      return Py_NewRef(entry.value);
    }
  }
  PyErr_SetString(PyExc_RuntimeError,
                  "Data attribute is not admitted for creation");
  return nullptr;
}
bool BPY_task_creation_callable(PyObject *self) {
  auto *state = current ? current->state_ : nullptr;
  return state && (self == state->new_mesh || self == state->new_object ||
                   self == state->link);
}
PyObject *BPY_task_creation_call(PyObject *self, PyObject *const *args,
                                 size_t nargsf, PyObject *kwnames) {
  auto &scope = *current;
  auto &state = *scope.state_;
  const bool link = self == state.link;
  const bool object = self == state.new_object;
  std::array<PyObject *, 2> values{};
  if (!parse(args, nargsf, kwnames, link ? "object" : "name",
             object ? "object_data" : nullptr, values)) {
    return nullptr;
  }
  BPYTaskMeshDispatchTarget target{};
  if (link) {
    if (!BPY_task_object_matches(values[0])) {
      PyErr_SetString(PyExc_RuntimeError,
                      "Link requires a declared task Object");
      return nullptr;
    }
  } else {
    if (!PyUnicode_CheckExact(values[0]) ||
        PyUnicode_GetLength(values[0]) > 1024) {
      PyErr_SetString(PyExc_TypeError,
                      "Creation name requires an exact bounded string");
      return nullptr;
    }
    if (object && !BPY_task_mesh_dispatch_target(values[1], target)) {
      return nullptr;
    }
  }
  PyObject *result = nullptr;
  try {
    result = BPY_task_context_dispatch(
        scope.dispatcher_, state.epoch, state.scene_handle,
        [&state, values, link, object, handle = target.handle]() -> PyObject * {
          return link ? PyObject_CallOneArg(state.link, values[0])
                      : state.create(object, values[0], values[1], handle);
        },
        {values[0], values[1]}, scope.waiting_.deadline,
        scope.waiting_.cancelled,
        link ? blender::mixar::parallel::RelationsChange
             : blender::mixar::parallel::NoChange);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  if (!result || link) {
    return result;
  }
  auto *root = static_cast<BPYTaskRootOwned *>(
      PyCapsule_GetPointer(result, "mixar.task.created_root"));
  if (!root) {
    Py_DECREF(result);
    return nullptr;
  }
  // Only this worker mutates its TLS chain. No Python/native callbacks, native
  // lease or Main vector access occur during adoption of the completed record.
  scope.roots_.adopt(*root, scope.dispatcher_, state.epoch, scope.checkpoint_,
                     scope.waiting_);
  PyObject *value = Py_NewRef(object ? root->object->object : root->mesh);
  Py_DECREF(result);
  return value;
}

PyObject *BPY_task_primitive_call(const char *name, PyObject *kwargs) {
  if (!current || !current->state_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Primitive operators require task creation admission");
    return nullptr;
  }
  auto &scope = *current;
  auto &state = *scope.state_;
  PyObject *receipt = BPY_task_context_dispatch(
      scope.dispatcher_, state.epoch, state.scene_handle,
      [&state, name, kwargs] { return state.primitive(name, kwargs); },
      {kwargs}, scope.waiting_.deadline, scope.waiting_.cancelled,
      blender::mixar::parallel::RelationsChange);
  if (!receipt) {
    return nullptr;
  }
  auto *root = static_cast<BPYTaskRootOwned *>(
      PyCapsule_GetPointer(receipt, "mixar.task.created_root"));
  if (!root) {
    Py_DECREF(receipt);
    return nullptr;
  }
  scope.roots_.adopt(*root, scope.dispatcher_, state.epoch, scope.checkpoint_,
                     scope.waiting_);
  Py_DECREF(receipt);
  if (!BPY_task_context_set_active_owned(root->object->object)) {
    return nullptr;
  }
  PyObject *finished = PyUnicode_FromString("FINISHED");
  PyObject *result = finished ? PySet_New(nullptr) : nullptr;
  if (result && PySet_Add(result, finished) < 0) {
    Py_CLEAR(result);
  }
  Py_XDECREF(finished);
  return result;
}

PyObject *BPY_task_id_copy(PyObject *source, PyObject *token, bool object) {
  BPYTaskObjectViewTarget object_target{};
  BPYTaskMeshDispatchTarget mesh_target{};
  const bool owned =
      object ? BPY_task_object_view_target(source, token, object_target)
             : BPY_task_mesh_vertex_target(source, token, mesh_target);
  if (!owned) {
    PyErr_SetString(PyExc_ReferenceError,
                    "Copy method belongs to an expired or foreign task root");
    return nullptr;
  }
  if (!current || !current->state_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "ID copy requires task creation admission");
    return nullptr;
  }
  PyObject *mesh = object ? object_target.root->mesh : source;
  auto &scope = *current;
  auto &state = *scope.state_;
  PyObject *result = BPY_task_context_dispatch(
      scope.dispatcher_, state.epoch, state.scene_handle,
      [&state, source, mesh, object] {
        return state.copy(source, mesh, object);
      },
      {source, mesh, token}, scope.waiting_.deadline, scope.waiting_.cancelled);
  if (!result) {
    return nullptr;
  }
  auto *root = static_cast<BPYTaskRootOwned *>(
      PyCapsule_GetPointer(result, "mixar.task.created_root"));
  if (!root) {
    Py_DECREF(result);
    return nullptr;
  }
  scope.roots_.adopt(*root, scope.dispatcher_, state.epoch, scope.checkpoint_,
                     scope.waiting_);
  PyObject *value = Py_NewRef(object ? root->object->object : root->mesh);
  Py_DECREF(result);
  return value;
}
