/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <Python.h>
#include "BLI_mixar_node_bindings.hh"
#include <memory>
#include <vector>

struct BPYTaskMaterialRoot;
struct StructRNA;
enum class BPYTaskNodeView { Tree, Nodes, Node, Inputs, Outputs, Socket, Links, Link, Method };
struct BPYTaskNodeRoot {
  PyObject *value = nullptr;
  const BPYTaskMaterialRoot *owner = nullptr;
  const BPYTaskNodeRoot *parent = nullptr;
  BPYTaskNodeView view;
  blender::mixar::parallel::NodeElementToken token;
  void *address = nullptr;
  StructRNA *rna_type = nullptr;
  const char *method = nullptr;
  ~BPYTaskNodeRoot();
  /** Main only, inside a drained dispatcher barrier. Validate before RNA. */
  bool valid() const;
};
/** Main owns Python references and tree metadata through worker join. */
struct BPYTaskNodes {
  // Declared before roots so their Python references drain before tree release.
  blender::mixar::parallel::NodeTreeBindings bindings;
  std::vector<std::unique_ptr<BPYTaskNodeRoot>> roots;
  BPYTaskNodes();
  ~BPYTaskNodes();
  PyObject *bind(PyObject *, BPYTaskNodeView, const BPYTaskMaterialRoot &,
                 const BPYTaskNodeRoot *parent = nullptr, const char *method = nullptr);
};
bool BPY_task_node_matches(PyObject *);
bool BPY_task_node_callable(PyObject *);
PyObject *BPY_task_node_tree(const BPYTaskMaterialRoot &);
PyObject *BPY_task_node_getattro(PyObject *, PyObject *);
int BPY_task_node_setattro(PyObject *, PyObject *, PyObject *);
PyObject *BPY_task_node_item(PyObject *, PyObject *);
Py_ssize_t BPY_task_node_length(PyObject *);
PyObject *BPY_task_node_get(PyObject *, PyObject *);
PyObject *BPY_task_node_call(PyObject *, PyObject *const *, size_t, PyObject *);
