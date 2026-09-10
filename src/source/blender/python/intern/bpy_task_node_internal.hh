/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_node.hh"
#include <functional>
#include <initializer_list>
#include <utility>
namespace blender::bke { struct bNodeType; }
const BPYTaskNodeRoot *BPY_task_node_find(PyObject *);
PyObject *BPY_task_node_adopt(PyObject *);
PyObject *BPY_task_node_dispatch_impl(const BPYTaskMaterialRoot &, std::function<PyObject *()>,
                                std::initializer_list<PyObject *>, bool writing = false);
PyObject *BPY_task_node_bind_result(BPYTaskNodes &, PyObject *, BPYTaskNodeView, const BPYTaskMaterialRoot &,
                                  const BPYTaskNodeRoot * = nullptr, const char * = nullptr);
bool BPY_task_node_builtin(const BPYTaskNodeRoot &);
/** Main only: inspect registered native ShaderNode identity before any callback. */
bool BPY_task_node_type_admitted(const blender::bke::bNodeType *);

template<typename Action>
PyObject *BPY_task_node_dispatch(const BPYTaskMaterialRoot &owner, Action action,
                                std::initializer_list<PyObject *> keepalive, bool writing = false) {
  try { return BPY_task_node_dispatch_impl(owner, std::move(action), keepalive, writing); }
  catch (const std::bad_alloc &) { return PyErr_NoMemory(); }
}
