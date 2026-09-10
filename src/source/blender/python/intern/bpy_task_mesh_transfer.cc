/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_task_mesh_transfer.hh"
#include "bpy_task_admission.hh"
#include "bpy_task_context_dispatch.hh"
#include "bpy_task_copy.hh"
#include "bpy_task_mesh_access.hh"
#include "bpy_task_vertex.hh"
#include "bpy_task_material.hh"

#include "../generic/py_capi_owned_float_buffer.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_mixar_task_mesh.hh"

namespace {
thread_local BPYTaskMeshTransferScope *current_scope = nullptr;
} // namespace

BPYTaskMeshTransferScope::BPYTaskMeshTransferScope(
    BPy_StructRNA *mesh, BPy_PropertyRNA *collection,
    blender::mixar::parallel::NativeHandle handle, uint64_t epoch,
    BPYTaskNativeCheckpoint checkpoint, BPYTaskConflictWait waiting,
    BPYTaskMainDispatcher *dispatcher, PyObject *vertex_type)
    : vertex_type_(Py_XNewRef(vertex_type)), mesh_(mesh),
      collection_(collection), handle_(handle), epoch_(epoch),
      checkpoint_(checkpoint), waiting_(waiting), dispatcher_(dispatcher),
      previous_(current_scope) {
  Py_INCREF(reinterpret_cast<PyObject *>(collection_));
  Py_INCREF(reinterpret_cast<PyObject *>(mesh_));
  current_scope = this;
}
BPYTaskMeshTransferScope::~BPYTaskMeshTransferScope() {
  BLI_assert(current_scope == this);
  current_scope = previous_;
  Py_XDECREF(vertex_type_);
  Py_XDECREF(vertex_add_);
  Py_XDECREF(mesh_transform_);
  Py_DECREF(reinterpret_cast<PyObject *>(collection_));
  Py_DECREF(reinterpret_cast<PyObject *>(mesh_));
}
bool BPY_task_mesh_transfer_active() {
  return current_scope != nullptr || BPY_task_admission_active() ||
         BPY_task_unmanaged_blocked();
}

BPYTaskMeshTransferScope *BPYTaskMeshTransferScope::for_mesh(PyObject *self) {
  for (auto *scope = current_scope; scope; scope = scope->previous_) {
    if (self == reinterpret_cast<PyObject *>(scope->mesh_)) {
      return scope;
    }
  }
  return nullptr;
}
BPYTaskMeshTransferScope *
BPYTaskMeshTransferScope::for_collection(PyObject *self) {
  for (auto *scope = current_scope; scope; scope = scope->previous_) {
    if (self == reinterpret_cast<PyObject *>(scope->collection_)) {
      return scope;
    }
  }
  return nullptr;
}
BPYTaskMeshTransferScope *
BPYTaskMeshTransferScope::for_callable(PyObject *self) {
  for (auto *scope = current_scope; scope; scope = scope->previous_) {
    if (self == scope->vertex_add_ || self == scope->mesh_transform_) {
      return scope;
    }
  }
  return nullptr;
}

bool BPY_task_mesh_dispatch_target(PyObject *mesh,
                                   BPYTaskMeshDispatchTarget &target) {
  auto *scope = BPYTaskMeshTransferScope::for_mesh(mesh);
  if (!scope || !scope->dispatcher_ ||
      mesh != reinterpret_cast<PyObject *>(scope->mesh_)) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Mesh is outside the declared dispatch scope");
    return false;
  }
  target = {scope->dispatcher_, scope->handle_, scope->epoch_, scope->waiting_};
  return true;
}

PyObject *BPY_task_mesh_struct_getattro(BPy_StructRNA *self, PyObject *pyname) {
  auto *scope =
      BPYTaskMeshTransferScope::for_mesh(reinterpret_cast<PyObject *>(self));
  if (!scope || self != scope->mesh_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Mesh is outside the prepared task scope");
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
    return BPY_task_id_copy_method(reinterpret_cast<PyObject *>(self),
                                   scope->vertex_type_, false);
  }
  if (std::strcmp(name, "materials") == 0) {
    return BPY_task_material_slots(reinterpret_cast<PyObject *>(self));
  }
  if (std::strcmp(name, "from_pydata") == 0 && scope->dispatcher_) {
    /* The real Python method's first instruction routes the whole operation
     * through Main. Do not run its legacy body on a worker. */
    return PyObject_GenericGetAttr(reinterpret_cast<PyObject *>(self), pyname);
  }
  if (std::strcmp(name, "transform") == 0 && scope->dispatcher_) {
    if (!scope->mesh_transform_) {
      PyObject *mesh = reinterpret_cast<PyObject *>(self);
      try {
        scope->mesh_transform_ = BPY_task_context_dispatch(
            *scope->dispatcher_, scope->epoch_, scope->handle_,
            [mesh] { return PyObject_GetAttrString(mesh, "transform"); },
            {mesh}, scope->waiting_.deadline, scope->waiting_.cancelled);
      } catch (const std::bad_alloc &) {
        return PyErr_NoMemory();
      }
      if (!scope->mesh_transform_) {
        return nullptr;
      }
    }
    return Py_NewRef(scope->mesh_transform_);
  }
  const bool vertices = std::strcmp(name, "vertices") == 0;
  if (!vertices && std::strcmp(name, "name") != 0) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Mesh attribute is not admitted in this task scope");
    return nullptr;
  }
  MixarMeshInfo info;
  if (!BPY_task_mesh_detached({}, scope->waiting_, [&] {
        return BKE_mixar_task_mesh_info(scope->handle_, scope->epoch_, info);
      })) {
    return nullptr;
  }
  if (vertices) {
    return Py_NewRef(reinterpret_cast<PyObject *>(scope->collection_));
  }
  return PyUnicode_DecodeUTF8(info.name.data(), Py_ssize_t(info.name.size()),
                              "surrogateescape");
}

PyObject *BPY_task_mesh_collection_getattro(BPy_PropertyRNA *self,
                                            PyObject *pyname) {
  auto *scope = BPYTaskMeshTransferScope::for_collection(
      reinterpret_cast<PyObject *>(self));
  if (!scope || self != scope->collection_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Collection is outside the prepared task scope");
    return nullptr;
  }
  const char *name = PyUnicode_AsUTF8(pyname);
  if (!name) {
    return nullptr;
  }
  if (std::strcmp(name, "__class__") == 0) {
    return Py_NewRef(reinterpret_cast<PyObject *>(Py_TYPE(self)));
  }
  if (std::strcmp(name, "add") == 0 && scope->dispatcher_) {
    if (!scope->vertex_add_) {
      try {
        PyObject *collection = reinterpret_cast<PyObject *>(self);
        scope->vertex_add_ = BPY_task_context_dispatch(
            *scope->dispatcher_, scope->epoch_, scope->handle_,
            [collection] { return PyObject_GetAttrString(collection, "add"); },
            {collection}, scope->waiting_.deadline, scope->waiting_.cancelled);
      } catch (const std::bad_alloc &) {
        return PyErr_NoMemory();
      }
      if (!scope->vertex_add_) {
        return nullptr;
      }
    }
    return Py_NewRef(scope->vertex_add_);
  }
  if (std::strcmp(name, "foreach_get") != 0 &&
      std::strcmp(name, "foreach_set") != 0) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Collection attribute is not admitted in this task scope");
    return nullptr;
  }
  /* Only these immutable built-in method descriptors are admitted. Generic
   * Python binding avoids RNA collection-type lookup and its mutable caches. */
  return PyObject_GenericGetAttr(reinterpret_cast<PyObject *>(self), pyname);
}

PyObject *BPY_task_mesh_function_call(PyObject *callable, PyObject *const *args,
                                      size_t nargsf, PyObject *kwnames) {
  auto *scope = BPYTaskMeshTransferScope::for_callable(callable);
  if (scope && callable == scope->mesh_transform_) {
    return BPY_task_mesh_transform_call(args, nargsf, kwnames, scope->handle_,
                                        scope->epoch_, scope->waiting_);
  }
  if (!scope || !scope->dispatcher_ || callable != scope->vertex_add_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "RNA function is outside the declared main-dispatch scope");
    return nullptr;
  }
  if (kwnames && !PyTuple_CheckExact(kwnames)) {
    PyErr_SetString(PyExc_TypeError, "Invalid RNA keyword names");
    return nullptr;
  }
  const Py_ssize_t nargs = PyVectorcall_NARGS(nargsf);
  const bool positional =
      nargs == 1 && (!kwnames || PyTuple_GET_SIZE(kwnames) == 0);
  const bool keyword =
      nargs == 0 && kwnames && PyTuple_GET_SIZE(kwnames) == 1 &&
      PyUnicode_Check(PyTuple_GET_ITEM(kwnames, 0)) &&
      PyUnicode_CompareWithASCIIString(PyTuple_GET_ITEM(kwnames, 0), "count") ==
          0;
  if ((!positional && !keyword) || !PyLong_CheckExact(args[0])) {
    PyErr_SetString(PyExc_TypeError,
                    "Vertex allocation requires one exact integer count");
    return nullptr;
  }
  const long count = PyLong_AsLong(args[0]);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (count < 0 || count > 100000) {
    PyErr_SetString(PyExc_ValueError,
                    "Vertex allocation count must be in 0..100000");
    return nullptr;
  }
  PyObject *tuple = positional ? PyTuple_Pack(1, args[0]) : PyTuple_New(0);
  PyObject *kwargs =
      keyword ? Py_BuildValue("{s:O}", "count", args[0]) : nullptr;
  if (!tuple || (keyword && !kwargs)) {
    Py_XDECREF(tuple);
    Py_XDECREF(kwargs);
    return nullptr;
  }
  PyObject *result = nullptr;
  try {
    result = BPY_task_context_dispatch(
        *scope->dispatcher_, scope->epoch_, scope->handle_,
        [callable, tuple, kwargs] {
          return PyObject_Call(callable, tuple, kwargs);
        },
        {callable, tuple, kwargs}, scope->waiting_.deadline,
        scope->waiting_.cancelled, blender::mixar::parallel::GeometryChange);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  Py_DECREF(tuple);
  Py_XDECREF(kwargs);
  return result;
}

Py_ssize_t BPY_task_mesh_collection_length(BPy_PropertyRNA *self) {
  auto *scope = BPYTaskMeshTransferScope::for_collection(
      reinterpret_cast<PyObject *>(self));
  if (!scope || self != scope->collection_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Collection is outside the prepared task scope");
    return -1;
  }
  MixarMeshInfo info;
  if (!BPY_task_mesh_detached({}, scope->waiting_, [&] {
        return BKE_mixar_task_mesh_info(scope->handle_, scope->epoch_, info);
      })) {
    return -1;
  }
  return info.vertices;
}
PyObject *BPY_task_mesh_collection_transfer(BPy_PropertyRNA *self,
                                            PyObject *args, bool set) {
  auto *scope = BPYTaskMeshTransferScope::for_collection(
      reinterpret_cast<PyObject *>(self));
  if (!scope || self != scope->collection_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Collection is outside the prepared mesh transfer scope");
    return nullptr;
  }
  const char *attribute;
  PyObject *sequence;
  if (!PyArg_ParseTuple(args, "sO:foreach_get/set", &attribute, &sequence)) {
    return nullptr;
  }
  if (std::strcmp(attribute, "co") != 0) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Only mesh vertex coordinates are admitted in this scope");
    return nullptr;
  }
  auto checkpoint = scope->checkpoint_;
  scope->checkpoint_ = {};
  if (set) {
    return BPY_task_mesh_positions_set(scope->handle_, scope->epoch_, sequence,
                                       checkpoint, scope->waiting_);
  }
  Py_buffer view = {};
  if (PyObject_GetBuffer(sequence, &view,
                         PyBUF_WRITABLE | PyBUF_FORMAT | PyBUF_C_CONTIGUOUS) <
      0) {
    return nullptr;
  }
  if (view.ndim != 1 || view.itemsize != sizeof(float) || !view.format ||
      std::strcmp(view.format, "f") != 0 || view.len < 0 ||
      view.len % sizeof(float) != 0) {
    PyBuffer_Release(&view);
    PyErr_SetString(
        PyExc_TypeError,
        "Mesh snapshot output requires a contiguous float32 buffer");
    return nullptr;
  }
  PyObject *snapshot = BPY_task_mesh_positions_get(
      scope->handle_, scope->epoch_, view.len / sizeof(float), checkpoint,
      scope->waiting_);
  if (!snapshot) {
    PyBuffer_Release(&view);
    return nullptr;
  }
  if (view.len) {
    std::memcpy(view.buf, PyBytes_AS_STRING(snapshot), size_t(view.len));
  }
  Py_DECREF(snapshot);
  PyBuffer_Release(&view);
  Py_RETURN_NONE;
}

PyObject *
BPY_task_mesh_positions_set(blender::mixar::parallel::NativeHandle handle,
                            uint64_t epoch, PyObject *input,
                            BPYTaskNativeCheckpoint checkpoint,
                            BPYTaskConflictWait waiting) {
  PyC_OwnedFloatBuffer buffer;
  if (!buffer.from_python(input)) {
    return nullptr;
  }
  if (!BPY_task_mesh_detached(checkpoint, waiting, [&] {
        return BKE_mixar_task_mesh_positions_set(
            handle, epoch, {buffer.data(), int64_t(buffer.size())});
      })) {
    return nullptr;
  }
  Py_RETURN_NONE;
}

PyObject *
BPY_task_mesh_positions_get(blender::mixar::parallel::NativeHandle handle,
                            uint64_t epoch, Py_ssize_t count,
                            BPYTaskNativeCheckpoint checkpoint,
                            BPYTaskConflictWait waiting) {
  if (count < 0 || size_t(count) > size_t(PY_SSIZE_T_MAX) / sizeof(float)) {
    PyErr_SetString(PyExc_OverflowError, "Invalid mesh snapshot size");
    return nullptr;
  }
  std::vector<float> values;
  try {
    values.resize(size_t(count));
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  } catch (const std::length_error &) {
    PyErr_SetString(PyExc_OverflowError, "Mesh snapshot is too large");
    return nullptr;
  }
  if (!BPY_task_mesh_detached(checkpoint, waiting, [&] {
        return BKE_mixar_task_mesh_positions_get(handle, epoch,
                                                 {values.data(), count});
      })) {
    return nullptr;
  }
  return PyBytes_FromStringAndSize(
      reinterpret_cast<const char *>(values.data()),
      count * Py_ssize_t(sizeof(float)));
}

PyObject *BPY_task_mesh_transform(blender::mixar::parallel::NativeHandle handle,
                                  uint64_t epoch,
                                  const std::array<float, 16> &matrix,
                                  BPYTaskConflictWait waiting) {
  const blender::float4x4 transform(matrix.data());
  if (!BPY_task_mesh_detached({}, waiting, [&] {
        return BKE_mixar_task_mesh_transform(handle, epoch, transform);
      })) {
    return nullptr;
  }
  Py_RETURN_NONE;
}

bool BPY_task_mesh_vertex_target(PyObject *mesh, PyObject *token,
                                 BPYTaskMeshDispatchTarget &target) {
  for (auto *scope = current_scope; scope; scope = scope->previous_) {
    if (mesh == reinterpret_cast<PyObject *>(scope->mesh_) && token &&
        scope->vertex_type_ == token &&
        BKE_mixar_task_access_registry().snapshot().epoch == scope->epoch_) {
      target = {scope->dispatcher_, scope->handle_, scope->epoch_,
                scope->waiting_};
      return true;
    }
  }
  return false;
}
PyObject *BPY_task_mesh_collection_item(BPy_PropertyRNA *self,
                                        Py_ssize_t index) {
  auto *scope = BPYTaskMeshTransferScope::for_collection(
      reinterpret_cast<PyObject *>(self));
  if (!scope || !scope->vertex_type_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Indexed vertices require an owning task root");
    return nullptr;
  }
  return BPY_task_vertex_new(reinterpret_cast<PyObject *>(scope->mesh_),
                             scope->vertex_type_, index);
}

PyObject *BPY_task_mesh_collection_iter(BPy_PropertyRNA *self) {
  auto *scope = BPYTaskMeshTransferScope::for_collection(
      reinterpret_cast<PyObject *>(self));
  if (!scope || !scope->vertex_type_) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Vertex iteration requires an owning task root");
    return nullptr;
  }
  return BPY_task_vertex_iter_new(reinterpret_cast<PyObject *>(scope->mesh_),
                                  scope->vertex_type_);
}

bool BPY_task_mesh_collection_owned(BPy_PropertyRNA *self) {
  auto *scope = BPYTaskMeshTransferScope::for_collection(
      reinterpret_cast<PyObject *>(self));
  return scope && scope->vertex_type_;
}
