/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_roots.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "DNA_ID.h"
#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "bpy_rna.hh"
#include "bpy_task_vertex.hh"
#include <set>

BPYTaskRootOwned::~BPYTaskRootOwned() {
  BLI_assert(BLI_thread_is_main());
  PyObject *error = PyErr_GetRaisedException();
  Py_XDECREF(mesh);
  Py_XDECREF(collection);
  Py_XDECREF(vertex_type);
  PyErr_SetRaisedException(error);
}

std::unique_ptr<BPYTaskRootOwned>
BPY_task_root_prepare(const BPYTaskScriptRoot &input, uint64_t epoch) {
  if (!BLI_thread_is_main() ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned() ||
      BKE_mixar_task_access_registry().snapshot().epoch != epoch) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Root preparation requires Main and a live epoch");
    return nullptr;
  }
  if (!input.mesh || !input.collection || !input.handle ||
      !BPy_PropertyRNA_Check(input.collection)) {
    PyErr_SetString(
        PyExc_ValueError,
        "Declared root requires a Mesh and its vertices collection");
    return nullptr;
  }
  const PointerRNA *mesh = pyrna_struct_as_ptr(input.mesh, &RNA_Mesh);
  auto *collection = reinterpret_cast<BPy_PropertyRNA *>(input.collection);
  if (!mesh || pyrna_prop_validity_check(collection) < 0) {
    return nullptr;
  }
  ID *id = mesh->owner_id;
  PointerRNA mesh_value = *mesh;
  if (!id || mesh->data != id ||
      BKE_libblock_find_session_uid(G_MAIN, id->session_uid) != id ||
      collection->ptr->owner_id != id || collection->ptr->data != mesh->data ||
      collection->prop != RNA_struct_find_property(&mesh_value, "vertices") ||
      BKE_mixar_task_publish(*id).resource != input.handle.resource) {
    PyErr_SetString(PyExc_ValueError,
                    "Declared Mesh, vertices and native handle must agree");
    return nullptr;
  }
  auto root = std::make_unique<BPYTaskRootOwned>();
  root->mesh = Py_NewRef(input.mesh);
  root->collection = Py_NewRef(input.collection);
  root->handle = input.handle;
  root->vertex_type = BPY_task_vertex_type_new();
  if (!root->vertex_type) {
    return nullptr;
  }
  if (input.object && input.object != Py_None) {
    root->object =
        BPY_task_object_prepare(input.object, input.mesh, input.handle, epoch);
    if (!root->object) {
      return nullptr;
    }
  }
  return root;
}

bool BPY_task_roots_prepare(const BPYTaskScript &script,
                            BPYTaskRootSet &roots) {
  if (!BLI_thread_is_main() || !roots.empty() ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned() ||
      BKE_mixar_task_access_registry().snapshot().epoch != script.epoch) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Root preparation requires Main and a live epoch");
    return false;
  }
  const bool primary = script.mesh || script.collection || bool(script.handle);
  if ((primary && (!script.mesh || !script.collection || !script.handle)) ||
      (!primary && (!script.scene || script.scene == Py_None))) {
    PyErr_SetString(PyExc_ValueError, "Declare a complete primary root or "
                                      "supply a Scene without a primary root");
    return false;
  }
  if (script.additional_roots.size() > BPY_TASK_MAX_ROOTS - size_t(primary)) {
    PyErr_SetString(PyExc_ValueError,
                    "Script supports at most 64 declared roots");
    return false;
  }
  roots.reserve(script.additional_roots.size() + size_t(primary));
  std::set<PyObject *> objects;
  auto append = [&](const BPYTaskScriptRoot &input) {
    if (input.object && input.object != Py_None &&
        !objects.insert(input.object).second) {
      PyErr_SetString(PyExc_ValueError,
                      "Object is declared more than once in this script");
      return false;
    }
    auto root = BPY_task_root_prepare(input, script.epoch);
    if (!root) {
      return false;
    }
    roots.push_back(std::move(root));
    return true;
  };
  if (primary && !append({script.mesh, script.collection, script.active_object,
                          script.handle})) {
    return false;
  }
  for (const auto &input : script.additional_roots) {
    if (!append(input)) {
      return false;
    }
  }
  return true;
}

BPYTaskRootScopes::BPYTaskRootScopes(const BPYTaskRootSet &roots,
                                     BPYTaskMainDispatcher &dispatcher,
                                     uint64_t epoch,
                                     BPYTaskNativeCheckpoint checkpoint,
                                     BPYTaskConflictWait waiting) {
  BLI_assert(roots.size() <= BPY_TASK_MAX_ROOTS);
  for (const auto &root : roots) {
    adopt(*root, dispatcher, epoch, checkpoint, waiting);
  }
}
void BPYTaskRootScopes::adopt(const BPYTaskRootOwned &root,
                              BPYTaskMainDispatcher &dispatcher, uint64_t epoch,
                              BPYTaskNativeCheckpoint checkpoint,
                              BPYTaskConflictWait waiting) {
  BLI_assert(count_ < BPY_TASK_MAX_ROOTS);
  objects_[count_].emplace(root.object.get(), dispatcher, waiting);
  meshes_[count_].emplace(reinterpret_cast<BPy_StructRNA *>(root.mesh),
                          reinterpret_cast<BPy_PropertyRNA *>(root.collection),
                          root.handle, epoch, checkpoint, waiting, &dispatcher,
                          root.vertex_type);
  ++count_;
}

BPYTaskRootScopes::~BPYTaskRootScopes() {
  while (count_ > 0) {
    --count_;
    meshes_[count_].reset();
    objects_[count_].reset();
  }
}
