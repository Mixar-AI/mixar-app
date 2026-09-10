/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_mesh_transfer.hh"
void BPY_task_vertex_register(); // Main, before any worker exists.
PyObject *BPY_task_vertex_type_new();
PyObject *BPY_task_mesh_collection_item(BPy_PropertyRNA *, Py_ssize_t);
bool BPY_task_mesh_vertex_target(PyObject *mesh, PyObject *token,
                                 BPYTaskMeshDispatchTarget &target);
PyObject *BPY_task_vertex_new(PyObject *mesh, PyObject *token,
                              Py_ssize_t index);

PyObject *BPY_task_mesh_collection_iter(BPy_PropertyRNA *);
PyObject *BPY_task_vertex_iter_new(PyObject *mesh, PyObject *token);

bool BPY_task_mesh_collection_owned(BPy_PropertyRNA *);
