/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_node_internal.hh"
#include "bpy_task_creation.hh"
#include <cstring>
#include "BKE_node.hh"

namespace {
bool collection(BPYTaskNodeView view) {
  return view == BPYTaskNodeView::Nodes || view == BPYTaskNodeView::Inputs ||
         view == BPYTaskNodeView::Outputs || view == BPYTaskNodeView::Links;
}
BPYTaskNodeView item_view(BPYTaskNodeView view) {
  if (view == BPYTaskNodeView::Nodes) { return BPYTaskNodeView::Node; }
  if (view == BPYTaskNodeView::Links) { return BPYTaskNodeView::Link; }
  return BPYTaskNodeView::Socket;
}
bool valid_key(PyObject *key) {
  if (PyLong_CheckExact(key)) { return true; }
  if (PyUnicode_CheckExact(key) && PyUnicode_GetLength(key) <= 1024) { return true; }
  PyErr_SetString(PyExc_TypeError, "Node lookup requires an exact integer or bounded string");
  return false;
}
PyObject *bad_arguments() {
  PyErr_SetString(PyExc_TypeError, "Unsupported arguments for admitted node operation");
  return nullptr;
}
}
PyObject *BPY_task_node_item(PyObject *self, PyObject *key) {
  const auto *root = BPY_task_node_find(self);
  if (!root || !collection(root->view) || !valid_key(key)) {
    if (!PyErr_Occurred()) { return bad_arguments(); }
    return nullptr;
  }
  auto &state = *BPY_task_material_scope()->creation.materials->nodes;
  return BPY_task_node_dispatch(*root->owner, [root, key, &state] {
    if (!root->valid()) { return static_cast<PyObject *>(nullptr); }
    return BPY_task_node_bind_result(state, PyObject_GetItem(root->value, key),
                                    item_view(root->view), *root->owner, root);
  }, {self, key});
}
Py_ssize_t BPY_task_node_length(PyObject *self) {
  const auto *root = BPY_task_node_find(self);
  if (!root || !collection(root->view)) { bad_arguments(); return -1; }
  PyObject *result = BPY_task_node_dispatch(*root->owner, [root] {
    if (!root->valid()) { return static_cast<PyObject *>(nullptr); }
    const Py_ssize_t size = PyObject_Length(root->value);
    return size < 0 ? nullptr : PyLong_FromSsize_t(size);
  }, {self});
  if (!result) { return -1; }
  const Py_ssize_t size = PyLong_AsSsize_t(result);
  Py_DECREF(result);
  return size;
}
PyObject *BPY_task_node_get(PyObject *self, PyObject *args) {
  const auto *root = BPY_task_node_find(self);
  if (!root || !collection(root->view) || PyTuple_GET_SIZE(args) != 1) { return bad_arguments(); }
  PyObject *key = PyTuple_GET_ITEM(args, 0);
  if (!PyUnicode_CheckExact(key) || !valid_key(key)) { return bad_arguments(); }
  auto &state = *BPY_task_material_scope()->creation.materials->nodes;
  return BPY_task_node_dispatch(*root->owner, [root, key, &state] {
    if (!root->valid()) { return static_cast<PyObject *>(nullptr); }
    PyObject *get = PyObject_GetAttrString(root->value, "get");
    if (!get) { return static_cast<PyObject *>(nullptr); }
    PyObject *value = PyObject_CallOneArg(get, key);
    Py_DECREF(get);
    return BPY_task_node_bind_result(state, value, item_view(root->view), *root->owner, root);
  }, {self, key});
}
PyObject *BPY_task_node_call(PyObject *self, PyObject *const *args, size_t nargsf, PyObject *names) {
  const auto *method = BPY_task_node_find(self);
  if (!method || method->view != BPYTaskNodeView::Method) { return bad_arguments(); }
  const auto *root = method->parent;
  const auto count = PyVectorcall_NARGS(nargsf);
  const auto keywords = names ? PyTuple_GET_SIZE(names) : 0;
  const bool create = std::strcmp(method->method, "new") == 0;
  const bool remove = std::strcmp(method->method, "remove") == 0;
  const bool clear = std::strcmp(method->method, "clear") == 0;
  const BPYTaskNodeRoot *first = nullptr, *second = nullptr;
  PyObject *argument = nullptr;
  if (create && root->view == BPYTaskNodeView::Nodes) {
    if (count == 1 && keywords == 0) { argument = args[0]; }
    else if (count == 0 && keywords == 1 &&
             PyUnicode_CompareWithASCIIString(PyTuple_GET_ITEM(names, 0), "type") == 0) { argument = args[0]; }
    else { return bad_arguments(); }
    if (!PyUnicode_CheckExact(argument)) { return bad_arguments(); }
    bool admitted = false;
    for (const char *name : {"ShaderNodeValue", "ShaderNodeRGB", "ShaderNodeMath",
                            "ShaderNodeEmission", "ShaderNodeBsdfPrincipled", "ShaderNodeOutputMaterial"}) {
      admitted |= PyUnicode_CompareWithASCIIString(argument, name) == 0;
    }
    if (!admitted) {
      PyErr_SetString(PyExc_RuntimeError, "Node type is outside the admitted task contract");
      return nullptr;
    }
  }
  else if (create && root->view == BPYTaskNodeView::Links) {
    if (count != 2 || keywords != 0) { return bad_arguments(); }
    first = BPY_task_node_find(args[0]);
    second = BPY_task_node_find(args[1]);
    if (!first || !second || first->view != BPYTaskNodeView::Socket || second->view != BPYTaskNodeView::Socket) {
      return bad_arguments();
    }
  }
  else if (remove) {
    if (count != 1 || keywords != 0) { return bad_arguments(); }
    first = BPY_task_node_find(args[0]);
    if (!first || first->view != item_view(root->view)) { return bad_arguments(); }
  }
  else if (!clear || count != 0 || keywords != 0) { return bad_arguments(); }
  auto &state = *BPY_task_material_scope()->creation.materials->nodes;
  PyObject *arguments = PyTuple_New(argument ? 1 : count);
  if (!arguments) { return nullptr; }
  if (argument) { PyTuple_SET_ITEM(arguments, 0, Py_NewRef(argument)); }
  else {
    for (Py_ssize_t i = 0; i < Py_ssize_t(count); ++i) { PyTuple_SET_ITEM(arguments, i, Py_NewRef(args[i])); }
  }
  PyObject *result = BPY_task_node_dispatch(*root->owner, [method, root, first, second, arguments, create, &state] {
    if (!method->valid() || (first && !first->valid()) || (second && !second->valid())) {
      return static_cast<PyObject *>(nullptr);
    }
    // Native lifetime alone is not enough: prohibit sockets/nodes from a
    // different tree, before RNA has any chance to dereference them.
    for (const auto *item : {first, second}) {
      if (!item) { continue; }
      const auto *tree = item;
      while (tree->parent) { tree = tree->parent; }
      if (tree->token.value != root->token.value) {
        PyErr_SetString(PyExc_ValueError, "Node operation arguments must belong to this tree");
        return static_cast<PyObject *>(nullptr);
      }
    }
    if (create && root->view == BPYTaskNodeView::Nodes) {
      const char *type = PyUnicode_AsUTF8(PyTuple_GET_ITEM(arguments, 0));
      if (!type) { return static_cast<PyObject *>(nullptr); }
      auto *native = blender::bke::node_type_find(type);
      if (!native || native->rna_ext.data || native->rna_ext.call || native->initfunc_api ||
          native->freefunc_api || native->copyfunc_api) {
        PyErr_SetString(PyExc_RuntimeError, "Requested node type must be native and registered");
        return static_cast<PyObject *>(nullptr);
      }
    }
    PyObject *value = PyObject_CallObject(method->value, arguments);
    return create ? BPY_task_node_bind_result(state, value, item_view(root->view), *root->owner, root) : value;
  }, {self, arguments}, true);
  PyObject *error = PyErr_GetRaisedException();
  Py_DECREF(arguments);
  PyErr_SetRaisedException(error);
  return result;
}
