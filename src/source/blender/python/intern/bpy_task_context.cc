/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_task_context.hh"

#include <cstring>

#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "DNA_ID.h"
#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "bpy_capi_utils.hh"
#include "bpy_rna.hh"
#include "bpy_task_object.hh"

namespace {

struct TaskContext {
  PyObject_HEAD bContext *context;
  PyObject *wrapper;
  PyObject *overrides;
  PyObject *previous;
  unsigned long owner_thread;
  bool entered;
  bool finished;
  bool previous_write;
  uint64_t scene_resource;
  uint64_t scene_epoch;
};

/* Thread-state dictionaries own the stack. TLS is only a borrowed fast path,
 * cleared before deallocation can run Python callbacks on this thread. */
thread_local TaskContext *current = nullptr;
constexpr const char *stack_key = "mixar.native_task_context";

bool valid(TaskContext *scope) {
  auto &registry = BKE_mixar_task_access_registry();
  if (!scope || scope->finished || !scope->context || !scope->wrapper ||
      registry.snapshot().epoch != scope->scene_epoch ||
      !registry.contains_handle({scope->scene_resource})) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_ReferenceError, "Task context has expired");
    }
    return false;
  }
  return true;
}

void release_context(TaskContext *scope) {
  if (scope->wrapper) {
    pyrna_invalidate(reinterpret_cast<BPy_DummyPointerRNA *>(scope->wrapper));
  }
  if (scope->context) {
    /* No temp_override managers are admitted for these contexts yet. */
    CTX_rna_disallow_write_set_p(scope->context, nullptr);
    bContext_PyState discarded;
    CTX_py_state_push(scope->context, &discarded, nullptr);
    if (discarded.py_context && discarded.py_context != scope->overrides) {
      Py_DECREF(static_cast<PyObject *>(discarded.py_context));
    }
    CTX_free(scope->context);
    scope->context = nullptr;
  }
  Py_CLEAR(scope->wrapper);
  Py_CLEAR(scope->overrides);
  scope->finished = true;
}

int traverse(TaskContext *self, visitproc visit, void *arg) {
  Py_VISIT(self->wrapper);
  Py_VISIT(self->overrides);
  Py_VISIT(self->previous);
  return 0;
}

int clear(TaskContext *self) {
  if (current == self) {
    current = reinterpret_cast<TaskContext *>(self->previous);
    pyrna_write_set(self->previous_write);
  }
  release_context(self);
  Py_CLEAR(self->previous);
  return 0;
}

void dealloc(TaskContext *self) {
  PyTypeObject *type = Py_TYPE(self);
  PyObject_GC_UnTrack(self);
  clear(self);
  type->tp_free(reinterpret_cast<PyObject *>(self));
  Py_DECREF(type);
}

PyObject *enter(TaskContext *self, PyObject *) {
  if (self->entered || self->finished) {
    PyErr_SetString(PyExc_RuntimeError, "Task context scopes are single-use");
    return nullptr;
  }
  if (!valid(self)) {
    return nullptr;
  }
  PyObject *thread_dict = PyThreadState_GetDict();
  if (!thread_dict) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Task context needs an attached Python thread");
    return nullptr;
  }
  PyObject *result = PyLong_FromVoidPtr(self->context);
  if (!result) {
    return nullptr;
  }
  self->previous = Py_XNewRef(reinterpret_cast<PyObject *>(current));
  self->previous_write = pyrna_write_check();
  if (PyDict_SetItemString(thread_dict, stack_key,
                           reinterpret_cast<PyObject *>(self)) < 0) {
    Py_CLEAR(self->previous);
    Py_DECREF(result);
    return nullptr;
  }
  self->owner_thread = PyThread_get_thread_ident();
  self->entered = true;
  current = self;
  pyrna_write_set(false);
  pyrna_context_init(self->context);
  return result;
}

PyObject *exit_task(TaskContext *self) {
  if (current != self || self->owner_thread != PyThread_get_thread_ident()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Task scopes must exit on their thread in stack order");
    return nullptr;
  }
  PyObject *thread_dict = PyThreadState_GetDict();
  const int result =
      self->previous
          ? PyDict_SetItemString(thread_dict, stack_key, self->previous)
          : PyDict_DelItemString(thread_dict, stack_key);
  if (result < 0) {
    return nullptr;
  }
  current = reinterpret_cast<TaskContext *>(self->previous);
  pyrna_write_set(self->previous_write);
  release_context(self);
  Py_CLEAR(self->previous);
  Py_RETURN_FALSE;
}

PyObject *exit_scope(TaskContext *self, PyObject *args) {
  if (PyTuple_GET_SIZE(args) != 3) {
    PyErr_SetString(PyExc_TypeError, "__exit__ expects the exception triple");
    return nullptr;
  }
  return exit_task(self);
}

PyMethodDef methods[] = {
    {"__enter__", reinterpret_cast<PyCFunction>(enter), METH_NOARGS, nullptr},
    {"__exit__", reinterpret_cast<PyCFunction>(exit_scope), METH_VARARGS,
     nullptr},
    {nullptr, nullptr, 0, nullptr},
};

PyType_Slot slots[] = {
    {Py_tp_dealloc, reinterpret_cast<void *>(dealloc)},
    {Py_tp_traverse, reinterpret_cast<void *>(traverse)},
    {Py_tp_clear, reinterpret_cast<void *>(clear)},
    {Py_tp_methods, methods},
    {0, nullptr},
};
PyType_Spec spec = {"_bpy.TaskContextScope", sizeof(TaskContext), 0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC, slots};

} // namespace

bool BPY_task_context_active() { return current != nullptr; }

bool BPY_task_context_enter(PyObject *scope) {
  PyObject *result = enter(reinterpret_cast<TaskContext *>(scope), nullptr);
  const bool entered = result != nullptr;
  Py_XDECREF(result);
  return entered;
}
bool BPY_task_context_exit(PyObject *scope) {
  PyObject *result = exit_task(reinterpret_cast<TaskContext *>(scope));
  const bool exited = result != nullptr;
  Py_XDECREF(result);
  return exited;
}

PyObject *BPY_task_context_capture() {
  if (!current) {
    Py_RETURN_NONE;
  }
  if (!valid(current)) {
    return nullptr;
  }
  PyObject *values[3] = {};
  const char *names[] = {"scene", "active_object", "selected_objects"};
  bool ready = true;
  for (int i = 0; ready && i < 3; ++i) {
    ready =
        PyDict_GetItemStringRef(current->overrides, names[i], &values[i]) == 1;
  }
  PyObject *snapshot =
      ready ? PyTuple_Pack(3, values[0], values[1], values[2]) : nullptr;
  for (PyObject *value : values) {
    Py_XDECREF(value);
  }
  if (!snapshot && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_RuntimeError, "Task context snapshot is incomplete");
  }
  return snapshot;
}

PyObject *BPY_task_context_call(PyObject *snapshot,
                                const std::function<PyObject *()> &action) {
  const auto ownership = BKE_mixar_task_access_registry().snapshot();
  if (!BLI_thread_is_main() || current || !ownership.barrier ||
      ownership.active_tasks != 0 ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Context dispatch requires drained Main outside a task");
    return nullptr;
  }
  PyObject *scope = nullptr;
  if (snapshot != Py_None) {
    // Factory validation dereferences RNA only here, under Main's barrier.
    scope = bpy_mixar_task_context(nullptr, snapshot);
    if (!scope) {
      return nullptr;
    }
    // RNA property updates publish to Main's message bus even in background
    // mode. Supply that Main-owned service without borrowing its window/area.
    bContext *main_context = BPY_context_get();
    if (!main_context || !CTX_wm_manager(main_context) ||
        !CTX_wm_message_bus(main_context)) {
      Py_DECREF(scope);
      PyErr_SetString(PyExc_RuntimeError,
                      "Context dispatch requires Main's message bus");
      return nullptr;
    }
    auto *native_scope = reinterpret_cast<TaskContext *>(scope);
    CTX_wm_manager_set(native_scope->context, CTX_wm_manager(main_context));
    PyObject *manager = PyObject_GetAttrString(
        reinterpret_cast<PyObject *>(bpy_context_module), "window_manager");
    const bool services_ready =
        manager && PyDict_SetItemString(native_scope->overrides,
                                        "window_manager", manager) == 0;
    Py_XDECREF(manager);
    if (!services_ready || !BPY_task_context_enter(scope)) {
      Py_XDECREF(scope);
      return nullptr;
    }
    // Only the fresh Main context gets write permission. The worker's TLS
    // remains read-only and is never installed on this thread.
    pyrna_write_set(true);
  }
  PyObject *result = nullptr;
  try {
    result = action();
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  } catch (...) {
    PyErr_SetString(PyExc_RuntimeError, "Context dispatch action failed");
  }
  if (scope) {
    PyObject *error = PyErr_GetRaisedException();
    if (!BPY_task_context_exit(scope)) {
      Py_CLEAR(result);
      PyObject *cleanup = PyErr_GetRaisedException();
      if (cleanup) {
        PyException_SetContext(cleanup, error);
        error = cleanup;
      }
    }
    Py_DECREF(scope);
    PyErr_SetRaisedException(error);
  }
  return result;
}

PyObject *BPY_task_context_getattro(BPy_StructRNA *self, PyObject *pyname) {
  if (self != bpy_context_module || !valid(current)) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_RuntimeError,
                      "Expected the active task context facade");
    }
    return nullptr;
  }
  const char *name = PyUnicode_AsUTF8(pyname);
  if (!name || !BPY_task_context_attribute_allowed(name)) {
    return nullptr;
  }
  if (std::strcmp(name, "__class__") == 0) {
    return Py_NewRef(reinterpret_cast<PyObject *>(Py_TYPE(self)));
  }
  PyObject *value = nullptr;
  if (PyDict_GetItemStringRef(current->overrides, name, &value) <= 0) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_RuntimeError,
                      "Task context value was not prepared");
    }
    return nullptr;
  }
  if (std::strcmp(name, "selected_objects") == 0 ||
      std::strcmp(name, "selected_editable_objects") == 0) {
    PyObject *list = PySequence_List(value);
    Py_DECREF(value);
    return list;
  }
  return value;
}

bContext *BPY_task_context_get() {
  return valid(current) ? current->context : nullptr;
}

BPy_StructRNA *BPY_task_context_resolve(BPy_StructRNA *self) {
  if (current && self == bpy_context_module) {
    return valid(current) ? reinterpret_cast<BPy_StructRNA *>(current->wrapper)
                          : nullptr;
  }
  return self;
}

bool BPY_task_context_attribute_allowed(const char *name) {
  static const char *allowed[] = {"scene",
                                  "view_layer",
                                  "active_object",
                                  "object",
                                  "selected_objects",
                                  "selected_editable_objects",
                                  "mode",
                                  "window",
                                  "workspace",
                                  "screen",
                                  "area",
                                  "region",
                                  "window_manager",
                                  "__class__"};
  for (const char *item : allowed) {
    if (name && std::strcmp(name, item) == 0) {
      return true;
    }
  }
  PyErr_SetString(PyExc_RuntimeError,
                  "Task context method routing is not implemented yet");
  return false;
}

PyObject *bpy_mixar_task_context(PyObject *, PyObject *args) {
  /* Preparation runs under the main thread's existing ownership, before
   * workers. Each context has a fresh native allocation and fresh Python
   * overrides. */
  if (!BLI_thread_is_main() || current) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Prepare task contexts on the main thread outside a task");
    return nullptr;
  }
  PyObject *scene, *object, *selection;
  if (!PyArg_ParseTuple(args, "OOO:_mixar_task_context", &scene, &object,
                        &selection)) {
    return nullptr;
  }
  const PointerRNA *scene_ptr = pyrna_struct_as_ptr(scene, &RNA_Scene);
  if (!scene_ptr) {
    return nullptr;
  }
  ID *scene_id = scene_ptr->owner_id;
  if (!scene_id || BKE_libblock_find_session_uid(
                       G_MAIN, scene_id->session_uid) != scene_id) {
    PyErr_SetString(PyExc_ValueError,
                    "Task scene must belong to the current Main");
    return nullptr;
  }
  const auto scene_handle = BKE_mixar_task_publish(*scene_id);
  if (!scene_handle) {
    PyErr_SetString(PyExc_RuntimeError, "Could not retain task scene identity");
    return nullptr;
  }
  if (object != Py_None && !pyrna_struct_as_ptr(object, &RNA_Object)) {
    return nullptr;
  }
  PyObject *items = PySequence_Tuple(selection);
  if (!items) {
    return nullptr;
  }
  for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(items); ++i) {
    if (!pyrna_struct_as_ptr(PyTuple_GET_ITEM(items, i), &RNA_Object)) {
      Py_DECREF(items);
      return nullptr;
    }
  }
  PyObject *type = PyType_FromSpec(&spec);
  if (!type) {
    Py_DECREF(items);
    return nullptr;
  }
  auto *scope = reinterpret_cast<TaskContext *>(
      reinterpret_cast<PyTypeObject *>(type)->tp_alloc(
          reinterpret_cast<PyTypeObject *>(type), 0));
  Py_DECREF(type);
  if (!scope) {
    Py_DECREF(items);
    return nullptr;
  }
  scope->context = CTX_create();
  scope->scene_resource = scene_handle.resource;
  scope->scene_epoch = BKE_mixar_task_access_registry().snapshot().epoch;
  CTX_data_main_set(scope->context, G_MAIN);
  CTX_data_scene_set(scope->context, reinterpret_cast<Scene *>(scene_id));
  CTX_py_init_set(scope->context, true);
  scope->overrides =
      Py_BuildValue("{s:O,s:O,s:O,s:O,s:O}", "scene", scene, "active_object",
                    object, "object", object, "selected_objects", items,
                    "selected_editable_objects", items);
  Py_DECREF(items);
  if (!scope->overrides) {
    Py_DECREF(scope);
    return nullptr;
  }
  PointerRNA pointer =
      RNA_pointer_create_discrete(nullptr, &RNA_Context, scope->context);
  scope->wrapper = pyrna_struct_CreatePyObject(&pointer);
  if (!scope->wrapper ||
      !BPY_rna_track_owner(
          scene_id, reinterpret_cast<BPy_DummyPointerRNA *>(scope->wrapper))) {
    Py_DECREF(scope);
    return nullptr;
  }
  bContext_PyState discarded;
  CTX_py_state_push(scope->context, &discarded, scope->overrides);
  // Resolve remaining scalar/wrapper values only during Main-owned preparation.
  for (const char *name : {"view_layer", "mode", "window", "workspace",
                           "screen", "area", "region", "window_manager"}) {
    PyObject *value = PyObject_GetAttrString(scope->wrapper, name);
    if (!value || PyDict_SetItemString(scope->overrides, name, value) < 0) {
      Py_XDECREF(value);
      Py_DECREF(scope);
      return nullptr;
    }
    Py_DECREF(value);
  }
  return reinterpret_cast<PyObject *>(scope);
}

bool BPY_task_context_set_active_owned(PyObject *object) {
  if (BLI_thread_is_main() || !valid(current) || !BPY_task_object_matches(object)) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_RuntimeError, "Context refresh requires an adopted worker Object");
    }
    return false;
  }
  PyObject *updated = PyDict_Copy(current->overrides);
  PyObject *selection = updated ? PyTuple_Pack(1, object) : nullptr;
  const bool ready = selection &&
      PyDict_SetItemString(updated, "active_object", object) == 0 &&
      PyDict_SetItemString(updated, "object", object) == 0 &&
      PyDict_SetItemString(updated, "selected_objects", selection) == 0 &&
      PyDict_SetItemString(updated, "selected_editable_objects", selection) == 0;
  Py_XDECREF(selection);
  if (!ready) { Py_XDECREF(updated); return false; }
  bContext_PyState previous;
  CTX_py_state_push(current->context, &previous, updated);
  BLI_assert(previous.py_context == current->overrides);
  Py_SETREF(current->overrides, updated);
  return true;
}
