/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_material.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_material.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_string.h"
#include "BLI_string_utf8.h"
#include "BLI_threads.h"
#include "DNA_ID.h"
#include "DNA_material_types.h"
#include "ED_node.hh"
#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "bpy_rna.hh"
#include "bpy_task_creation.hh"

namespace {
thread_local BPYTaskMaterialScope *current = nullptr;
}
BPYTaskMaterialRoot::~BPYTaskMaterialRoot() {
  Py_XDECREF(value);
  Py_XDECREF(owner);
  Py_XDECREF(append);
}
BPYTaskMaterials::~BPYTaskMaterials() {
  BLI_assert(BLI_thread_is_main());
  PyObject *error = PyErr_GetRaisedException();
  nodes.reset();
  roots.clear();
  Py_XDECREF(collection);
  Py_XDECREF(create);
  Py_XDECREF(get);
  PyErr_SetRaisedException(error);
}
bool BPYTaskMaterials::prepare(PyObject *data) {
  BLI_assert(BLI_thread_is_main());
  roots.reserve(128);
  nodes = std::make_unique<BPYTaskNodes>();
  collection = PyObject_GetAttrString(data, "materials");
  create = collection ? PyObject_GetAttrString(collection, "new") : nullptr;
  get = create ? PyObject_GetAttrString(collection, "get") : nullptr;
  return get != nullptr;
}
PyObject *BPYTaskMaterials::bind(PyObject *value, PyObject *mesh) {
  BLI_assert(BLI_thread_is_main());
  if (value == Py_None) {
    return Py_NewRef(Py_None);
  }
  const PointerRNA *ptr = pyrna_struct_as_ptr(mesh ? mesh : value,
                                              mesh ? &RNA_Mesh : &RNA_Material);
  if (!ptr) {
    return nullptr;
  }
  ID *id = ptr->owner_id;
  if (!id || ptr->data != id ||
      BKE_libblock_find_session_uid(G_MAIN, id->session_uid) != id) {
    PyErr_SetString(PyExc_ReferenceError,
                    "Material binding requires a live Main ID");
    return nullptr;
  }
  auto handle = BKE_mixar_task_publish(*id);
  if (!handle) {
    PyErr_SetString(PyExc_RuntimeError, "Could not publish material owner");
    return nullptr;
  }
  for (const auto &root : roots) {
    if (root->handle.resource == handle.resource && root->slots == bool(mesh)) {
      return PyCapsule_New(root.get(), "mixar.task.material_root", nullptr);
    }
  }
  if (roots.size() == 128) {
    PyErr_SetString(PyExc_RuntimeError, "Task material binding limit reached");
    return nullptr;
  }
  auto root = std::make_unique<BPYTaskMaterialRoot>();
  root->value = Py_NewRef(value);
  root->owner = Py_NewRef(mesh ? mesh : value);
  root->slots = mesh != nullptr;
  root->handle = handle;
  if (mesh) {
    root->append = PyObject_GetAttrString(value, "append");
    if (!root->append) {
      return nullptr;
    }
  }
  auto *address = root.get();
  roots.push_back(std::move(root));
  return PyCapsule_New(address, "mixar.task.material_root", nullptr);
}
PyObject *BPYTaskMaterials::create_material(BPYTaskCreation &creation,
                                            PyObject *name) {
  BLI_assert(BLI_thread_is_main());
  if (roots.size() == 128 ||
      creation.created.size() + creation.native_created.size() >=
          creation.capacity) {
    PyErr_SetString(PyExc_RuntimeError, "Task creation root limit reached");
    return nullptr;
  }
  const char *text = PyUnicode_AsUTF8(name);
  if (!text) {
    return nullptr;
  }
  // Match rna_Main_materials_new, but ledger the native ID before the default
  // node tree or Python wrapper can fail. Embedded nodes belong to this ID.
  char safe_name[MAX_ID_NAME - 2];
  BLI_strncpy(safe_name, text, sizeof(safe_name));
  BLI_str_utf8_invalid_strip(safe_name, strlen(safe_name));
  Material *material = BKE_material_add(G_MAIN, safe_name);
  creation.native_created.push_back(material->id.session_uid);
  id_us_min(&material->id);
  ED_node_shader_default(nullptr, G_MAIN, &material->id);
  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);
  PointerRNA ptr = RNA_id_pointer_create(&material->id);
  PyObject *value = pyrna_struct_CreatePyObject(&ptr);
  PyObject *result = value ? bind(value) : nullptr;
  Py_XDECREF(value);
  return result;
}
PyObject *
BPYTaskMaterials::find(blender::mixar::parallel::NativeHandle handle) const {
  BLI_assert(BLI_thread_is_main());
  for (const auto &root : roots) {
    if (root->handle.resource == handle.resource) {
      return root->owner;
    }
  }
  return nullptr;
}
BPYTaskMaterialScope::BPYTaskMaterialScope(BPYTaskCreation &creation,
                                           BPYTaskMainDispatcher &dispatcher,
                                           BPYTaskConflictWait waiting)
    : previous_(current), creation(creation), dispatcher(dispatcher),
      waiting(waiting) {
  current = this;
}
BPYTaskMaterialScope::~BPYTaskMaterialScope() {
  BLI_assert(current == this);
  current = previous_;
}
BPYTaskMaterialScope *BPY_task_material_scope() { return current; }
const BPYTaskMaterialRoot *BPYTaskMaterialScope::find(PyObject *value) const {
  for (size_t i = 0; i < count; ++i) {
    if (adopted[i]->value == value) {
      return adopted[i];
    }
  }
  return nullptr;
}
PyObject *BPYTaskMaterialScope::adopt(PyObject *capsule) {
  if (!capsule || capsule == Py_None) {
    return capsule;
  }
  auto *root = static_cast<BPYTaskMaterialRoot *>(
      PyCapsule_GetPointer(capsule, "mixar.task.material_root"));
  if (!root) {
    Py_DECREF(capsule);
    return nullptr;
  }
  if (!find(root->value)) {
    if (count == adopted.size()) {
      Py_DECREF(capsule);
      PyErr_SetString(PyExc_RuntimeError,
                      "Task material adoption limit reached");
      return nullptr;
    }
    adopted[count++] = root;
  }
  Py_DECREF(capsule);
  return Py_NewRef(root->value);
}
