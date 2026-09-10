/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <Python.h>
#include <functional>

struct bContext;
struct BPy_StructRNA;

/** Experimental owned-context scope. Does not authorize concurrent scene
 * access. */
bool BPY_task_context_active();
bContext *BPY_task_context_get();
/** Resolve only the canonical bpy.context facade; returns null with an
 * exception on expiry. */
BPy_StructRNA *BPY_task_context_resolve(BPy_StructRNA *self);
/** Temporary admission boundary until task context methods have lifetime-safe
 * routing. */
bool BPY_task_context_attribute_allowed(const char *name);
/** Owned facade reads. No legacy RNA/native object lookup on a worker. */
PyObject *BPY_task_context_getattro(BPy_StructRNA *self, PyObject *name);
/** Internal runner entry/exit for a manager created by the factory below.
 * Python attached. These do not authorize unaudited native access. */
bool BPY_task_context_enter(PyObject *scope);
bool BPY_task_context_exit(PyObject *scope);
/** Owned (scene, active object, immutable selection) snapshot, or None outside
 * a task. No native pointer dereference; attached caller owns the result. */
PyObject *BPY_task_context_capture();
/** Main-dispatch-only: validate the snapshot, create a fresh context and run an
 * audited callback with writes enabled. Requires the dispatch drain barrier.
 * Restores Main's context and write state on Python and C++ errors. */
PyObject *BPY_task_context_call(PyObject *snapshot,
                                const std::function<PyObject *()> &action);
PyObject *bpy_mixar_task_context(PyObject *, PyObject *args);

/** Worker-only refresh after adopting a Main-prepared Object root. Replaces
 * owned context values atomically; never changes shared view-layer selection. */
bool BPY_task_context_set_active_owned(PyObject *object);
