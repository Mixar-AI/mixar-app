/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <Python.h>
struct BaseMathObject;

/** Main-only preflight; register immutable callbacks before workers exist. */
void Mathutils_task_matrix_prepare();
/** Borrowed token is retained by runner preparation until all workers join. */
class MathutilsTaskMatrixScope {
  PyObject *previous_;

public:
  explicit MathutilsTaskMatrixScope(PyObject *token);
  ~MathutilsTaskMatrixScope();
  MathutilsTaskMatrixScope(const MathutilsTaskMatrixScope &) = delete;
  MathutilsTaskMatrixScope &
  operator=(const MathutilsTaskMatrixScope &) = delete;
};
/** Called only after a Matrix's private storage has been initialized. */
void Mathutils_task_matrix_attach(BaseMathObject *matrix);
bool Mathutils_task_matrix_owned(const BaseMathObject *matrix);
/** Predicate: does not set a Python exception. */
bool Mathutils_task_matrix_valid(const BaseMathObject *matrix);
/** Check with a ReferenceError for a missing or foreign scope. */
int Mathutils_task_matrix_require(BaseMathObject *matrix);
