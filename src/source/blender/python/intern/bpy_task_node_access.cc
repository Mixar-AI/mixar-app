/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_node_internal.hh"
#include "bpy_task_creation.hh"
#include "BKE_node.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "DNA_node_types.h"
#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include <cstring>
#include <cmath>

namespace {
PyObject *denied() {
  PyErr_SetString(PyExc_RuntimeError, "Node operation is outside the admitted task contract");
  return nullptr;
}
PyObject *snapshot(PyObject *value) {
  if (!value) { return nullptr; }
  if (PyUnicode_CheckExact(value) || PyFloat_CheckExact(value) ||
      PyLong_CheckExact(value) || PyBool_Check(value)) { return value; }
  PyObject *copy = PySequence_Tuple(value);
  Py_DECREF(value);
  return copy;
}
PyObject *input_snapshot(PyObject *value) {
  if (PyUnicode_CheckExact(value)) {
    if (PyUnicode_GetLength(value) <= 1024) { return Py_NewRef(value); }
    return denied();
  }
  if (PyFloat_CheckExact(value) || PyLong_CheckExact(value) || PyBool_Check(value)) {
    const double number = PyFloat_AsDouble(value);
    if (PyErr_Occurred()) { return nullptr; }
    if (!std::isfinite(number)) {
      PyErr_SetString(PyExc_ValueError, "Node values must be finite");
      return nullptr;
    }
    return Py_NewRef(value);
  }
  if (!PyTuple_CheckExact(value) && !PyList_CheckExact(value)) { return denied(); }
  PyObject *copy = PySequence_Tuple(value);
  if (!copy) { return nullptr; }
  bool valid = PyTuple_GET_SIZE(copy) >= 1 && PyTuple_GET_SIZE(copy) <= 4;
  for (Py_ssize_t i = 0; valid && i < PyTuple_GET_SIZE(copy); ++i) {
    PyObject *item = PyTuple_GET_ITEM(copy, i);
    valid = PyFloat_CheckExact(item) || PyLong_CheckExact(item) || PyBool_Check(item);
    if (valid) {
      valid = std::isfinite(PyFloat_AsDouble(item)) && !PyErr_Occurred();
    }
  }
  if (!valid) {
    Py_DECREF(copy);
    if (!PyErr_Occurred()) { PyErr_SetString(PyExc_TypeError, "Node vector requires 1-4 finite numbers"); }
    return nullptr;
  }
  return copy;
}
const char *method(BPYTaskNodeView view, const char *name) {
  if ((view == BPYTaskNodeView::Nodes || view == BPYTaskNodeView::Inputs ||
       view == BPYTaskNodeView::Outputs) && std::strcmp(name, "get") == 0) { return "get"; }
  if (view == BPYTaskNodeView::Nodes || view == BPYTaskNodeView::Links) {
    if (std::strcmp(name, "new") == 0) { return "new"; }
    if (std::strcmp(name, "remove") == 0) { return "remove"; }
    if (std::strcmp(name, "clear") == 0) { return "clear"; }
  }
  return nullptr;
}
bool property(BPYTaskNodeView view, const char *name) {
  if (view == BPYTaskNodeView::Node) {
    return std::strcmp(name, "name") == 0 || std::strcmp(name, "label") == 0 ||
           std::strcmp(name, "location") == 0 || std::strcmp(name, "operation") == 0;
  }
  return view == BPYTaskNodeView::Socket && std::strcmp(name, "default_value") == 0;
}
}
bool BPY_task_node_type_admitted(const blender::bke::bNodeType *type) {
  BLI_assert(BLI_thread_is_main());
  // Class names are not authority: a Python extension can derive from ShaderNode.
  // Match both registry identities and exclude every registered API callback.
  // Native poll/init/update/link callbacks execute only inside the Main barrier.
  return type && !type->rna_ext.data && !type->rna_ext.call && !type->rna_ext.free &&
      !type->initfunc_api && !type->freefunc_api && !type->copyfunc_api &&
      type->type_legacy != NODE_CUSTOM && type->type_legacy != NODE_CUSTOM_GROUP &&
      type->rna_ext.srna && RNA_struct_is_a(type->rna_ext.srna, &RNA_ShaderNode) &&
      RNA_struct_blender_type_get(type->rna_ext.srna) == type &&
      blender::bke::node_type_find(type->idname) == type;
}
bool BPY_task_node_builtin(const BPYTaskNodeRoot &root) {
  if (!root.valid()) { return false; }
  if (BPY_task_node_type_admitted(static_cast<const bNode *>(root.address)->typeinfo)) {
    return true;
  }
  denied();
  return false;
}
PyObject *BPY_task_node_tree(const BPYTaskMaterialRoot &owner) {
  auto &state = *BPY_task_material_scope()->creation.materials->nodes;
  return BPY_task_node_dispatch(owner, [&state, &owner] {
    return BPY_task_node_bind_result(state, PyObject_GetAttrString(owner.value, "node_tree"),
                                    BPYTaskNodeView::Tree, owner);
  }, {owner.value});
}
PyObject *BPY_task_node_getattro(PyObject *self, PyObject *pyname) {
  const auto *root = BPY_task_node_find(self);
  auto &state = *BPY_task_material_scope()->creation.materials->nodes;
  const char *name = PyUnicode_AsUTF8(pyname);
  if (!name) { return nullptr; }
  if (root->numeric_components && std::strcmp(name, "default_value") == 0) {
    return BPY_task_node_values(*root, nullptr);
  }
  return BPY_task_node_dispatch(*root->owner, [root, name, &state] {
    if (!root->valid()) { return static_cast<PyObject *>(nullptr); }
    if (const char *call = method(root->view, name)) {
      return BPY_task_node_bind_result(state, PyObject_GetAttrString(root->value, call),
                                      BPYTaskNodeView::Method, *root->owner, root, call);
    }
    if (root->view == BPYTaskNodeView::Tree) {
      if (std::strcmp(name, "nodes") == 0 || std::strcmp(name, "links") == 0) {
        return BPY_task_node_bind_result(state, PyObject_GetAttrString(root->value, name),
            std::strcmp(name, "nodes") == 0 ? BPYTaskNodeView::Nodes : BPYTaskNodeView::Links,
            *root->owner, root);
      }
    }
    if (root->view == BPYTaskNodeView::Node) {
      if (!BPY_task_node_builtin(*root)) { return static_cast<PyObject *>(nullptr); }
      if (std::strcmp(name, "inputs") == 0 || std::strcmp(name, "outputs") == 0) {
        return BPY_task_node_bind_result(state, PyObject_GetAttrString(root->value, name),
            std::strcmp(name, "inputs") == 0 ? BPYTaskNodeView::Inputs : BPYTaskNodeView::Outputs,
            *root->owner, root);
      }
    }
    if (property(root->view, name)) { return snapshot(PyObject_GetAttrString(root->value, name)); }
    return denied();
  }, {self, pyname});
}
int BPY_task_node_setattro(PyObject *self, PyObject *pyname, PyObject *value) {
  const auto *root = BPY_task_node_find(self);
  const char *name = PyUnicode_AsUTF8(pyname);
  if (!name) { return -1; }
  if (!value || !property(root->view, name)) { denied(); return -1; }
  if (root->numeric_components && std::strcmp(name, "default_value") == 0) {
    PyObject *result = BPY_task_node_values(*root, value);
    if (!result) { return -1; }
    Py_DECREF(result);
    return 0;
  }
  PyObject *copy = input_snapshot(value);
  if (!copy) { return -1; }
  PyObject *result = BPY_task_node_dispatch(*root->owner, [root, name, copy] {
    if (!root->valid() || (root->view == BPYTaskNodeView::Node && !BPY_task_node_builtin(*root))) {
      return static_cast<PyObject *>(nullptr);
    }
    if (PyObject_SetAttrString(root->value, name, copy) < 0) { return static_cast<PyObject *>(nullptr); }
    return Py_NewRef(Py_None);
  }, {self, pyname, copy}, true);
  PyObject *error = PyErr_GetRaisedException();
  Py_DECREF(copy);
  const bool ok = result != nullptr;
  Py_XDECREF(result);
  PyErr_SetRaisedException(error);
  return ok ? 0 : -1;
}
