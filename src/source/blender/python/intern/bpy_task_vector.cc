/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_vector.hh"
#include "../mathutils/mathutils.hh"
#include "bpy_task_context_dispatch.hh"
#include "bpy_task_object.hh"
#include <array>
#include <cmath>
#include <cstring>

namespace {
struct Owner {
  PyObject_HEAD PyObject *object;
  PyObject *name;
  PyObject *token;
  float baseline[3];
  bool read;
  short baseline_order;
  bool euler;
};
int traverse(Owner *self, visitproc visit, void *arg) {
  Py_VISIT(Py_TYPE(self));
  Py_VISIT(self->object);
  Py_VISIT(self->name);
  Py_VISIT(self->token);
  return 0;
}
int clear(Owner *self) {
  Py_CLEAR(self->object);
  Py_CLEAR(self->name);
  Py_CLEAR(self->token);
  return 0;
}
void dealloc(Owner *self) {
  PyTypeObject *type = Py_TYPE(self);
  PyObject_GC_UnTrack(self);
  clear(self);
  type->tp_free(self);
  Py_DECREF(type);
}
PyType_Slot slots[] = {{Py_tp_dealloc, reinterpret_cast<void *>(dealloc)},
                       {Py_tp_traverse, reinterpret_cast<void *>(traverse)},
                       {Py_tp_clear, reinterpret_cast<void *>(clear)},
                       {0, nullptr}};
PyType_Spec spec = {"_bpy.TaskVectorOwner", sizeof(Owner), 0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC, slots};

int check(BaseMathObject *self) {
  auto *owner = reinterpret_cast<Owner *>(self->cb_user);
  BPYTaskObjectViewTarget target;
  // Predicate intentionally sets no exception: mathutils.is_valid consumes it.
  return owner && owner->object && owner->token &&
                 BPY_task_object_view_target(owner->object, owner->token,
                                             target)
             ? 0
             : -1;
}
PyObject *snapshot(PyObject *object, PyObject *name, bool euler) {
  if (euler) {
    // Inactive quaternion/axis-angle channels are not admitted yet. Resolve
    // the real mode on Main, never through a worker-side RNA pointer.
    PyObject *mode = PyObject_GetAttrString(object, "rotation_mode");
    const char *text = mode ? PyUnicode_AsUTF8(mode) : nullptr;
    const short order =
        text ? euler_order_from_string(text, "Task Euler mode") : -1;
    Py_XDECREF(mode);
    if (order < 0) {
      return nullptr;
    }
    PyObject *view = PyObject_GetAttr(object, name);
    if (!view) {
      return nullptr;
    }
    PyObject *values = nullptr;
    if (Py_TYPE(view) != &euler_Type) {
      PyErr_SetString(PyExc_TypeError, "Expected an RNA Euler view on Main");
    } else if (BaseMath_ReadCallback(
                   reinterpret_cast<BaseMathObject *>(view)) == 0) {
      auto *rotation = reinterpret_cast<EulerObject *>(view);
      values = Py_BuildValue("(dddi)", double(rotation->eul[0]),
                             double(rotation->eul[1]), double(rotation->eul[2]),
                             int(rotation->order));
    }
    Py_DECREF(view);
    return values;
  }
  PyObject *view = PyObject_GetAttr(object, name);
  PyObject *values = view ? PySequence_Tuple(view) : nullptr;
  Py_XDECREF(view);
  return values;
}
PyObject *apply(PyObject *object, PyObject *name,
                const std::array<float, 3> &values,
                const std::array<float, 3> &baseline, int index, bool euler,
                short order, short baseline_order) {
  PyObject *before = snapshot(object, name, euler);
  if (!before) {
    return nullptr;
  }
  bool matches = PyTuple_GET_SIZE(before) == (euler ? 4 : 3);
  if (matches && euler) {
    matches = PyLong_AsLong(PyTuple_GET_ITEM(before, 3)) == baseline_order;
  }
  for (int i = 0; matches && i < 3; ++i) {
    if (index == -1 || index == i) {
      matches = PyFloat_AsDouble(PyTuple_GET_ITEM(before, i)) == baseline[i];
    }
  }
  if (!matches || PyErr_Occurred()) {
    Py_DECREF(before);
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_BlockingIOError,
                      "Task vector changed since its last read");
    }
    return nullptr;
  }
  PyObject *after = PyTuple_New(3);
  for (int i = 0; after && i < 3; ++i) {
    PyObject *value = index == -1 || index == i
                          ? PyFloat_FromDouble(values[i])
                          : Py_NewRef(PyTuple_GET_ITEM(before, i));
    if (!value) {
      Py_CLEAR(after);
      break;
    }
    PyTuple_SET_ITEM(after, i, value);
  }
  Py_DECREF(before);
  bool wrote = false;
  if (after && euler) {
    PyObject *view = PyObject_GetAttr(object, name);
    if (view && Py_TYPE(view) == &euler_Type) {
      auto *rotation = reinterpret_cast<EulerObject *>(view);
      // The normal RNA Euler callback publishes angles and rotation order in
      // this one exclusive Main action, including Blender's update hooks.
      if (BaseMath_ReadCallback(rotation) == 0) {
        for (int i = 0; i < 3; ++i) {
          rotation->eul[i] = PyFloat_AS_DOUBLE(PyTuple_GET_ITEM(after, i));
        }
        rotation->order = index == -1 ? order : baseline_order;
        wrote = BaseMath_WriteCallback(rotation) == 0;
      }
    } else if (view) {
      PyErr_SetString(PyExc_TypeError, "Expected an RNA Euler view on Main");
    }
    Py_XDECREF(view);
  } else if (after) {
    wrote = PyObject_SetAttr(object, name, after) == 0;
  }
  Py_XDECREF(after);
  return wrote ? snapshot(object, name, euler) : nullptr;
}

int transfer(BaseMathObject *self, bool write, int index) {
  auto *owner = reinterpret_cast<Owner *>(self->cb_user);
  BPYTaskObjectViewTarget target;
  if (!owner || !owner->object || !owner->token ||
      !BPY_task_object_view_target(owner->object, owner->token, target)) {
    PyErr_SetString(PyExc_ReferenceError,
                    "Task vector is outside its owning script scope");
    return -1;
  }
  std::array<float, 3> values, baseline;
  std::memcpy(values.data(), self->data, sizeof(owner->baseline));
  std::memcpy(baseline.data(), owner->baseline, sizeof(owner->baseline));
  if (write) {
    if (!owner->read || index < -1 || index > 2) {
      PyErr_SetString(PyExc_RuntimeError,
                      "Task vector has no valid read snapshot");
      return -1;
    }
    for (int i = 0; i < 3; ++i) {
      if ((index == -1 || index == i) && !std::isfinite(values[i])) {
        PyErr_SetString(PyExc_ValueError,
                        "Task vector requires finite coordinates");
        return -1;
      }
    }
  }
  const bool euler = owner->euler;
  const short order = euler ? reinterpret_cast<EulerObject *>(self)->order : 0;
  const short baseline_order = owner->baseline_order;
  PyObject *object = owner->object, *name = owner->name, *result = nullptr;
  try {
    result = BPY_task_context_dispatch(
        *target.dispatcher, target.root->epoch, target.root->handle,
        [=] {
          return write ? apply(object, name, values, baseline, index, euler,
                               order, baseline_order)
                       : snapshot(object, name, euler);
        },
        {object, name}, target.waiting.deadline, target.waiting.cancelled,
        write ? blender::mixar::parallel::TransformChange : blender::mixar::parallel::NoChange);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  if (!result) {
    return -1;
  }
  bool valid =
      PyTuple_CheckExact(result) && PyTuple_GET_SIZE(result) == (euler ? 4 : 3);
  for (int i = 0; valid && i < 3; ++i) {
    values[i] = PyFloat_AsDouble(PyTuple_GET_ITEM(result, i));
    valid = !PyErr_Occurred();
  }
  short observed_order = 0;
  if (valid && euler) {
    observed_order = PyLong_AsLong(PyTuple_GET_ITEM(result, 3));
    valid = !PyErr_Occurred();
  }
  Py_DECREF(result);
  if (!valid) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_RuntimeError, "Invalid Main vector snapshot");
    }
    return -1;
  }
  std::memcpy(self->data, values.data(), sizeof(owner->baseline));
  std::memcpy(owner->baseline, values.data(), sizeof(owner->baseline));
  if (euler) {
    reinterpret_cast<EulerObject *>(self)->order = observed_order;
    owner->baseline_order = observed_order;
  }
  owner->read = true;
  return 0;
}
int get(BaseMathObject *self, int) { return transfer(self, false, -1); }
int set(BaseMathObject *self, int) { return transfer(self, true, -1); }
int get_index(BaseMathObject *self, int, int) { return get(self, 0); }
int set_index(BaseMathObject *self, int, int index) {
  return transfer(self, true, index);
}
Mathutils_Callback callbacks = {check, get, set, get_index, set_index};
} // namespace

namespace {
unsigned char registered_callback = 0;
bool callback_registered = false;
}
void BPY_task_vector_register() {
  if (!callback_registered) {
    registered_callback = Mathutils_RegisterCallback(&callbacks);
    callback_registered = true;
  }
}
bool BPY_task_vector_prepare(BPYTaskObjectRoot &root) {
  // Token creation is Main-only; callbacks are registered before workers exist.
  root.view_type = PyType_FromSpec(&spec);
  if (!root.view_type) {
    return false;
  }
  BPY_task_vector_register();
  root.view_callback = registered_callback;
  return true;
}
PyObject *BPY_task_vector_new(PyObject *object, PyObject *name) {
  BPYTaskObjectViewTarget target;
  if (!BPY_task_object_view_target(object, nullptr, target)) {
    PyErr_SetString(PyExc_ReferenceError,
                    "No active Object scope for task vector");
    return nullptr;
  }
  auto *type = reinterpret_cast<PyTypeObject *>(target.root->view_type);
  auto *owner = reinterpret_cast<Owner *>(type->tp_alloc(type, 0));
  if (!owner) {
    return nullptr;
  }
  owner->object = Py_NewRef(object);
  owner->name = Py_NewRef(name);
  // The private token stays unchanged even if Python changes __class__.
  owner->token = Py_NewRef(target.root->view_type);
  owner->euler = PyUnicode_CompareWithASCIIString(name, "rotation_euler") == 0;
  PyObject *view =
      owner->euler
          ? Euler_CreatePyObject_cb(
                reinterpret_cast<PyObject *>(owner),
                euler_order_from_string("XYZ", "Task Euler"),
                target.root->view_callback, 0)
          : Vector_CreatePyObject_cb(reinterpret_cast<PyObject *>(owner), 3,
                                     target.root->view_callback, 0);
  Py_DECREF(owner);
  if (view) {
    reinterpret_cast<BaseMathObject *>(view)->flag |= BASE_MATH_FLAG_TASK_OWNED;
  }
  if (view && get(reinterpret_cast<BaseMathObject *>(view), 0) < 0) {
    Py_CLEAR(view);
  }
  return view;
}

int BPY_task_vector_coerce(PyObject *object, PyObject *name, PyObject *value,
                           PyObject **coordinates) {
  BPYTaskObjectViewTarget target;
  if (!BPY_task_object_view_target(object, nullptr, target) ||
      (Py_TYPE(value) != &vector_Type && Py_TYPE(value) != &euler_Type)) {
    return 0;
  }
  auto *view = reinterpret_cast<BaseMathObject *>(value);
  if (!view->cb_user || view->cb_type != target.root->view_callback) {
    return 0;
  }
  if (check(view) < 0) {
    PyErr_SetString(PyExc_ReferenceError,
                    "Task vector is outside its owning script scope");
    return -1;
  }
  auto *owner = reinterpret_cast<Owner *>(view->cb_user);
  const int same_name = PyUnicode_Compare(owner->name, name);
  if (same_name == -1 && PyErr_Occurred()) {
    return -1;
  }
  if (owner->object == object && same_name == 0) {
    // Augmented assignment writes through the callback before Python assigns
    // the view back to its own property. Do not replay that mutation.
    return 1;
  }
  if (get(view, 0) < 0) {
    return -1;
  }
  for (int i = 0; i < 3; ++i) {
    if (!std::isfinite(view->data[i])) {
      PyErr_SetString(PyExc_ValueError,
                      "Task vector requires finite coordinates");
      return -1;
    }
  }
  *coordinates = Py_BuildValue("(ddd)", double(view->data[0]),
                               double(view->data[1]), double(view->data[2]));
  return *coordinates ? 0 : -1;
}
