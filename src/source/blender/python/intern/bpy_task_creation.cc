/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_creation.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DNA_ID.h"
#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "bpy_rna.hh"
#include "bpy_task_vector.hh"
#include "bpy_task_vertex.hh"

BPYTaskCreation::~BPYTaskCreation() {
  BLI_assert(BLI_thread_is_main());
  PyObject *error = PyErr_GetRaisedException();
  for (PyObject *value : {data, scene, meshes, objects, master, links, new_mesh,
                          new_object, link, operator_call}) {
    Py_XDECREF(value);
  }
  for (const auto &entry : created) {
    Py_DECREF(entry.value);
  }
  PyErr_SetRaisedException(error);
}
bool BPYTaskCreation::prepare(PyObject *input_scene, uint64_t input_epoch,
                              size_t initial_roots) {
  BLI_assert(BLI_thread_is_main());
  if (!input_scene || input_scene == Py_None ||
      initial_roots > BPY_TASK_MAX_ROOTS) {
    PyErr_SetString(PyExc_ValueError, "Creation requires a prepared Scene");
    return false;
  }
  const PointerRNA *ptr = pyrna_struct_as_ptr(input_scene, &RNA_Scene);
  if (!ptr) {
    return false;
  }
  scene_handle = BKE_mixar_task_publish(*ptr->owner_id);
  if (!scene_handle) {
    PyErr_SetString(PyExc_RuntimeError, "Could not register creation Scene");
    return false;
  }
  epoch = input_epoch;
  capacity = BPY_TASK_MAX_ROOTS - initial_roots;
  roots.reserve(capacity);
  created.reserve(capacity);
  native_created.reserve(capacity);
  scene = Py_NewRef(input_scene);
  PyObject *module = PyImport_ImportModule("bpy");
  data = module ? PyObject_GetAttrString(module, "data") : nullptr;
  Py_XDECREF(module);
  meshes = data ? PyObject_GetAttrString(data, "meshes") : nullptr;
  objects = meshes ? PyObject_GetAttrString(data, "objects") : nullptr;
  master = objects ? PyObject_GetAttrString(scene, "collection") : nullptr;
  links = master ? PyObject_GetAttrString(master, "objects") : nullptr;
  new_mesh = links ? PyObject_GetAttrString(meshes, "new") : nullptr;
  new_object = new_mesh ? PyObject_GetAttrString(objects, "new") : nullptr;
  link = new_object ? PyObject_GetAttrString(links, "link") : nullptr;
  if (!link) {
    return false;
  }
  materials = std::make_unique<BPYTaskMaterials>();
  if (!materials->prepare(data)) { return false; }
  PyObject *internal = PyImport_ImportModule("_bpy");
  PyObject *ops = internal ? PyObject_GetAttrString(internal, "ops") : nullptr;
  operator_call = ops ? PyObject_GetAttrString(ops, "call") : nullptr;
  Py_XDECREF(ops);
  Py_XDECREF(internal);
  if (!operator_call) {
    return false;
  }
  // Register global mathutils callbacks before the first scene-only worker.
  BPY_task_vector_register();
  BPY_task_vertex_register();
  return true;
}

PyObject *
BPYTaskCreation::create(bool object, PyObject *name, PyObject *mesh,
                        blender::mixar::parallel::NativeHandle mesh_handle) {
  BLI_assert(BLI_thread_is_main());
  // Count all created IDs, including a prior failure after native creation.
  if (created.size() + native_created.size() >= capacity) {
    PyErr_SetString(PyExc_RuntimeError, "Task creation root limit reached");
    return nullptr;
  }
  PyObject *value =
      object ? PyObject_CallFunctionObjArgs(new_object, name, mesh, nullptr)
             : PyObject_CallOneArg(new_mesh, name);
  if (!value) {
    return nullptr;
  }
  created.push_back(
      {0, value}); // Reserved; retain partial creation on failure.
  const PointerRNA *created_ptr = pyrna_struct_as_ptr(value, &RNA_ID);
  if (!created_ptr || !created_ptr->owner_id) {
    return nullptr;
  }
  created.back().session_uid = created_ptr->owner_id->session_uid;
  PyObject *root_mesh = object ? mesh : value;
  const PointerRNA *ptr = pyrna_struct_as_ptr(root_mesh, &RNA_Mesh);
  if (!ptr) {
    return nullptr;
  }
  if (!object) {
    mesh_handle = BKE_mixar_task_publish(*ptr->owner_id);
  }
  PyObject *vertices = PyObject_GetAttrString(root_mesh, "vertices");
  if (!vertices) {
    return nullptr;
  }
  auto root = BPY_task_root_prepare(
      {root_mesh, vertices, object ? value : nullptr, mesh_handle}, epoch);
  Py_DECREF(vertices);
  if (!root) {
    return nullptr;
  }
  auto *address = root.get();
  roots.push_back(
      std::move(root)); // Reserved; Main is the sole vector accessor.
  // The private receipt never reaches script globals. Its pointer is borrowed
  // from Main-owned roots, which outlive dispatcher completion and worker join.
  return PyCapsule_New(address, "mixar.task.created_root", nullptr);
}
ID *BPYTaskCreation::resolve(unsigned session_uid) const {
  BLI_assert(BLI_thread_is_main());
  if (!session_uid ||
      BKE_mixar_task_access_registry().snapshot().epoch != epoch) {
    return nullptr;
  }
  return BKE_libblock_find_session_uid(G_MAIN, session_uid);
}
bool BPYTaskCreation::publish(bool incremental) {
  BLI_assert(BLI_thread_is_main());
  bool valid = true, changed = false;
  auto tag = [&](unsigned uid, bool pending) {
    ID *id = resolve(uid);
    if (!id) {
      valid = false;
      return;
    }
    if (pending) {
      DEG_id_tag_update(id, GS(id->name) == ID_MA ? ID_RECALC_SHADING :
                             ID_RECALC_GEOMETRY | ID_RECALC_TRANSFORM);
      changed = true;
    }
  };
  for (size_t i = 0; i < created.size(); ++i) {
    tag(created[i].session_uid, !incremental || i >= published_created);
  }
  for (size_t i = 0; i < native_created.size(); ++i) {
    tag(native_created[i], !incremental || i >= published_native);
  }
  if (changed) {
    DEG_relations_tag_update(G_MAIN);
  }
  if (!valid) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Created IDs were removed or their scene epoch changed");
    return false;
  }
  published_created = created.size();
  published_native = native_created.size();
  return true;
}
PyObject *BPYTaskCreation::receipt(bool removed) const {
  BLI_assert(BLI_thread_is_main());
  PyObject *list = PyList_New(0);
  if (!list) {
    return nullptr;
  }
  auto append = [&](unsigned uid) {
    ID *id = resolve(uid);
    if (bool(id) == removed) {
      return true;
    }
    PyObject *value;
    if (removed) {
      value = PyLong_FromUnsignedLong(uid);
    } else {
      PointerRNA ptr = RNA_id_pointer_create(id);
      value = pyrna_struct_CreatePyObject(&ptr);
    }
    const bool ok = value && PyList_Append(list, value) == 0;
    Py_XDECREF(value);
    return ok;
  };
  bool valid = true;
  for (const auto &entry : created) {
    if (!(valid = append(entry.session_uid))) {
      break;
    }
  }
  if (valid) {
    for (unsigned uid : native_created) {
      if (!(valid = append(uid))) {
        break;
      }
    }
  }
  PyObject *result = valid ? PyList_AsTuple(list) : nullptr;
  Py_DECREF(list);
  return result;
}
