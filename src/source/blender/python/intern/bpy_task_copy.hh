/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <Python.h>

/** A no-argument copy method bound to a task root's immutable identity token.
 */
PyObject *BPY_task_id_copy_method(PyObject *owner, PyObject *token,
                                  bool object);
