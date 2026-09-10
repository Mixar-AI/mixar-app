/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "../bpy_task_script.hh"
bool BPY_task_creation_probe(const BPYTaskScript &prototype);
PyObject *bpy_mixar_task_creation_probe(PyObject *, PyObject *scene);
