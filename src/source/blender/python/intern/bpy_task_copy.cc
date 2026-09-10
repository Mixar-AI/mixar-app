/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_copy.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_main_invariants.hh"
#include "BKE_mesh_types.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "DNA_layer_types.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "bpy_rna.hh"
#include "bpy_task_creation.hh"

namespace {
PyObject *copy_call(PyObject *binding, PyObject *) {
  return BPY_task_id_copy(PyTuple_GET_ITEM(binding, 0),
                          PyTuple_GET_ITEM(binding, 1),
                          PyTuple_GET_ITEM(binding, 2) == Py_True);
}
PyMethodDef copy_method = {
    "copy", copy_call, METH_NOARGS,
    "Copy a declared Mesh or Object through task Main ownership."};
} // namespace

PyObject *BPY_task_id_copy_method(PyObject *owner, PyObject *token,
                                  bool object) {
  if (!token) {
    PyErr_SetString(PyExc_RuntimeError,
                    "ID copy requires a prepared root token");
    return nullptr;
  }
  PyObject *binding =
      PyTuple_Pack(3, owner, token, object ? Py_True : Py_False);
  if (!binding) {
    return nullptr;
  }
  PyObject *result = PyCFunction_New(&copy_method, binding);
  Py_DECREF(binding);
  return result;
}

PyObject *BPYTaskCreation::copy(PyObject *source, PyObject *expected_mesh,
                                bool object) {
  BLI_assert(BLI_thread_is_main());
  const PointerRNA *source_ptr =
      pyrna_struct_as_ptr(source, object ? &RNA_Object : &RNA_Mesh);
  const PointerRNA *mesh_ptr =
      source_ptr ? pyrna_struct_as_ptr(expected_mesh, &RNA_Mesh) : nullptr;
  if (!mesh_ptr) {
    return nullptr;
  }
  ID *source_id = source_ptr->owner_id;
  ID *mesh_id = mesh_ptr->owner_id;
  auto *mesh = static_cast<Mesh *>(mesh_ptr->data);
  if (!source_id || source_ptr->data != source_id || !mesh_id ||
      mesh_ptr->data != mesh_id ||
      BKE_libblock_find_session_uid(G_MAIN, source_id->session_uid) !=
          source_id ||
      BKE_libblock_find_session_uid(G_MAIN, mesh_id->session_uid) != mesh_id ||
      source_id->lib || source_id->override_library || mesh_id->lib ||
      mesh_id->override_library || mesh->runtime->edit_mesh || mesh->key) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Copy requires a local Main Mesh without edit-mode or shape-key data");
    return nullptr;
  }
  if (object) {
    auto *obj = static_cast<Object *>(source_ptr->data);
    if (obj->type != OB_MESH || obj->mode != OB_MODE_OBJECT ||
        obj->data != mesh) {
      PyErr_SetString(
          PyExc_RuntimeError,
          "Object copy requires its current declared Mesh in Object mode");
      return nullptr;
    }
  } else if (source_id != mesh_id) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Mesh copy source differs from the declared Mesh");
    return nullptr;
  }
  if (created.size() + native_created.size() >= capacity) {
    PyErr_SetString(PyExc_RuntimeError, "Task creation root limit reached");
    return nullptr;
  }
  // Match RNA_ID.copy's native operation and user count. No shape-key copy is
  // admitted, so this adds one Main ID. Capture it before wrapper allocation.
  ID *id = BKE_id_copy_for_use_in_bmain(G_MAIN, source_id);
  if (!id) {
    PyErr_SetString(PyExc_RuntimeError, "Native ID copy failed");
    return nullptr;
  }
  native_created.push_back(
      id->session_uid); // Capacity reserved before worker launch.
  if (object) {
    // New view-layer Bases inherit BASE_SELECTED from Object::base_flag.
    // A worker-created copy must not expand the host's live selection when
    // it is linked later; task selection remains in its owned context.
    reinterpret_cast<Object *>(id)->base_flag &= ~BASE_SELECTED;
  }
  id_us_min(id);
  BKE_main_ensure_invariants(*G_MAIN, *id);
  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);
  if (object && static_cast<Object *>(static_cast<void *>(id))->data != mesh) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Copied Object changed its shared Mesh binding");
    return nullptr;
  }
  PointerRNA ptr = RNA_id_pointer_create(id);
  PyObject *value = pyrna_struct_CreatePyObject(&ptr);
  PyObject *root_mesh = object ? Py_NewRef(expected_mesh) : Py_XNewRef(value);
  PyObject *vertices = value && root_mesh
                           ? PyObject_GetAttrString(root_mesh, "vertices")
                           : nullptr;
  std::unique_ptr<BPYTaskRootOwned> root;
  if (vertices) {
    root =
        BPY_task_root_prepare({root_mesh, vertices, object ? value : nullptr,
                               BKE_mixar_task_publish(object ? *mesh_id : *id)},
                              epoch);
  }
  Py_XDECREF(vertices);
  Py_XDECREF(root_mesh);
  Py_XDECREF(value);
  if (!root) {
    return nullptr;
  }
  auto *address = root.get();
  roots.push_back(std::move(root));
  return PyCapsule_New(address, "mixar.task.created_root", nullptr);
}
