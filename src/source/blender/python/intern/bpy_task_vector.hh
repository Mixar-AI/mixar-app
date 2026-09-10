/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <Python.h>
struct BPYTaskObjectRoot;
void BPY_task_vector_register(); // Main preflight, before workers exist.
bool BPY_task_vector_prepare(BPYTaskObjectRoot &root);
PyObject *BPY_task_vector_new(PyObject *object, PyObject *name);
/** 1: assignment to the same live binding is already satisfied; 0: optional
 * owned coordinates returned; -1: invalid/foreign task view. */
int BPY_task_vector_coerce(PyObject *object, PyObject *name, PyObject *value,
                           PyObject **coordinates);
