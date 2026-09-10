/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <Python.h>
struct PointerRNA;
int BPY_task_handlers_reset(PyObject *list, bool all, const char *marker);
void BPY_task_handlers_call(PyObject *list, PointerRNA **pointers, int count,
                            const char *name);
