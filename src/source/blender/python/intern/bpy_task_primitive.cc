/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_layer.hh"
#include "BKE_main.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_listbase.h"
#include "BLI_threads.h"
#include "DNA_ID.h"
#include "DNA_layer_types.h"
#include "DNA_object_types.h"
#include "ED_object.hh"
#include "RNA_access.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "bpy_capi_utils.hh"
#include "bpy_rna.hh"
#include "bpy_task_creation.hh"
#include <algorithm>
#include <functional>

namespace {
struct MainSnapshot {
  Scene *scene;
  ViewLayer *layer;
  Object *active;
  std::vector<uint64_t> ids;
  std::vector<Object *> selected;
  explicit MainSnapshot(bContext *context) {
    scene = CTX_data_scene(context);
    layer = CTX_data_view_layer(context);
    BKE_view_layer_synced_ensure(scene, layer);
    active = BKE_view_layer_active_object_get(layer);
    ids.reserve(BLI_listbase_count(&G_MAIN->objects) +
                BLI_listbase_count(&G_MAIN->meshes));
    for (auto *list : {&G_MAIN->objects, &G_MAIN->meshes}) {
      LISTBASE_FOREACH(ID *, id, list) { ids.push_back(id->session_uid); }
    }
    std::sort(ids.begin(), ids.end());
    LISTBASE_FOREACH(Base *, base, &layer->object_bases) {
      if (base->flag & BASE_SELECTED) {
        selected.push_back(base->object);
      }
    }
    std::sort(selected.begin(), selected.end(), std::less<Object *>());
  }
  bool existed(ID *id) const {
    return std::binary_search(ids.begin(), ids.end(), id->session_uid);
  }
  ~MainSnapshot() {
    BKE_view_layer_synced_ensure(scene, layer);
    LISTBASE_FOREACH(Base *, base, &layer->object_bases) {
      const bool was_selected =
          std::binary_search(selected.begin(), selected.end(), base->object,
                             std::less<Object *>());
      blender::ed::object::base_select(
          base, was_selected ? blender::ed::object::BA_SELECT
                             : blender::ed::object::BA_DESELECT);
    }
    layer->basact = active ? BKE_view_layer_base_find(layer, active) : nullptr;
  }
};
} // namespace

PyObject *BPYTaskCreation::primitive(const char *name, PyObject *kwargs) {
  BLI_assert(BLI_thread_is_main());
  if (created.size() + native_created.size() + 2 > capacity) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Primitive creation needs two available ID slots");
    return nullptr;
  }
  wmOperatorType *type = WM_operatortype_find(name, true);
  if (!type || !type->exec || type->rna_ext.call || type->rna_ext.data) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Primitive creation requires the native operator implementation");
    return nullptr;
  }
  bContext *context = BPY_context_get();
  if (!context || !CTX_data_scene(context) || !CTX_data_view_layer(context) ||
      CTX_data_edit_object(context)) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Primitive creation requires Object mode and a Scene view layer");
    return nullptr;
  }
  MainSnapshot before(
      context); // All snapshot allocation precedes the operator.
  PyObject *opname = PyUnicode_FromString(name);
  PyObject *mode = opname ? PyUnicode_FromString("EXEC_DEFAULT") : nullptr;
  PyObject *finished = mode ? PyUnicode_FromString("FINISHED") : nullptr;
  if (!finished) {
    Py_XDECREF(opname);
    Py_XDECREF(mode);
    return nullptr;
  }
  PyObject *status = PyObject_CallFunctionObjArgs(operator_call, opname, kwargs,
                                                  mode, Py_False, nullptr);
  Py_DECREF(opname);
  Py_DECREF(mode);
  const int done = status ? PySet_Contains(status, finished) : 0;
  Py_DECREF(finished);
  PyObject *error = PyErr_GetRaisedException();
  Object *object = nullptr;
  ID *mesh_id = nullptr;
  size_t added = 0;
  // Cube and plane's native make_prim_init allocate exactly one Object/Mesh.
  // Scan live Main IDs so failures that leave partial IDs are still attributed.
  for (auto *list : {&G_MAIN->meshes, &G_MAIN->objects}) {
    LISTBASE_FOREACH(ID *, id, list) {
      if (!before.existed(id)) {
        ++added;
        BLI_assert(created.size() + native_created.size() < capacity);
        native_created.push_back(id->session_uid); // Reserved before launch.
        if (GS(id->name) == ID_OB) {
          object = reinterpret_cast<Object *>(id);
        } else {
          mesh_id = id;
        }
      }
    }
  }
  // A native primitive can fail before make_prim_finish. Finalize only its new
  // object's temporary edit data, preserving any partial creation for
  // inspection.
  bool mode_restored = true;
  if (object && (object->mode & OB_MODE_EDIT)) {
    mode_restored = blender::ed::object::editmode_exit_ex(
        G_MAIN, before.scene, object, blender::ed::object::EM_FREEDATA);
  }
  Py_XDECREF(status);
  if (error) {
    PyErr_SetRaisedException(error);
    return nullptr;
  }
  if (done != 1 || !mode_restored || added != 2 || !object || !mesh_id ||
      object->data != mesh_id) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Primitive did not create exactly one finalized Mesh/Object pair");
    return nullptr;
  }
  PointerRNA object_ptr = RNA_id_pointer_create(&object->id);
  PointerRNA mesh_ptr = RNA_id_pointer_create(mesh_id);
  PyObject *pyobject = pyrna_struct_CreatePyObject(&object_ptr);
  PyObject *pymesh =
      pyobject ? pyrna_struct_CreatePyObject(&mesh_ptr) : nullptr;
  PyObject *vertices =
      pymesh ? PyObject_GetAttrString(pymesh, "vertices") : nullptr;
  std::unique_ptr<BPYTaskRootOwned> root;
  if (vertices) {
    root = BPY_task_root_prepare(
        {pymesh, vertices, pyobject, BKE_mixar_task_publish(*mesh_id)}, epoch);
  }
  Py_XDECREF(vertices);
  Py_XDECREF(pymesh);
  Py_XDECREF(pyobject);
  if (!root) {
    return nullptr;
  }
  auto *address = root.get();
  roots.push_back(std::move(root));
  return PyCapsule_New(address, "mixar.task.created_root", nullptr);
}
