/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_script.hh"
bool BPY_task_sources_prepare(PyObject *args,
                              std::vector<BPYTaskScript> &scripts,
                              BPYTaskScriptPolicy &policy);
bool BPY_task_source_host_active(); // Main-only registry metadata.
PyObject *bpy_mixar_task_source_control(PyObject *, PyObject *args);
