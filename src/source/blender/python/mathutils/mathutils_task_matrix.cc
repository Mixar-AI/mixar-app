/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mathutils_task_matrix.hh"
#include "mathutils.hh"
#include <atomic>

namespace {
thread_local PyObject *current = nullptr;
unsigned char callback_index = 0;
std::atomic<bool> prepared = false;
int check(BaseMathObject *self) {
  return Mathutils_task_matrix_valid(self) ? 0 : -1;
}
int access(BaseMathObject *self, int) {
  return Mathutils_task_matrix_require(self);
}
int access_index(BaseMathObject *self, int, int) {
  return Mathutils_task_matrix_require(self);
}
Mathutils_Callback callbacks = {check, access, access, access_index,
                                access_index};
} // namespace

void Mathutils_task_matrix_prepare() {
  if (prepared) {
    return;
  }
  callback_index = Mathutils_RegisterCallback(&callbacks);
  prepared = true;
}
MathutilsTaskMatrixScope::MathutilsTaskMatrixScope(PyObject *token)
    : previous_(current) {
  current = token;
}
MathutilsTaskMatrixScope::~MathutilsTaskMatrixScope() { current = previous_; }

void Mathutils_task_matrix_attach(BaseMathObject *matrix) {
  if (!current) {
    return;
  }
  BLI_assert(prepared && !matrix->cb_user &&
             !(matrix->flag & BASE_MATH_FLAG_IS_WRAP));
  matrix->cb_user = Py_NewRef(current);
  matrix->cb_type = callback_index;
  matrix->cb_subtype = 0;
  matrix->flag |= BASE_MATH_FLAG_TASK_OWNED;
  if (!PyObject_GC_IsTracked(reinterpret_cast<PyObject *>(matrix))) {
    PyObject_GC_Track(matrix);
  }
}
bool Mathutils_task_matrix_owned(const BaseMathObject *matrix) {
  return prepared && matrix->cb_user && matrix->cb_type == callback_index;
}
bool Mathutils_task_matrix_valid(const BaseMathObject *matrix) {
  return Mathutils_task_matrix_owned(matrix) && current &&
         matrix->cb_user == current;
}
int Mathutils_task_matrix_require(BaseMathObject *matrix) {
  if (!Mathutils_task_matrix_valid(matrix)) {
    PyErr_SetString(PyExc_ReferenceError,
                    "Matrix is outside its owning script scope");
    return -1;
  }
  return 0;
}

int Mathutils_task_matrix_guard(BaseMathObject *self, bool predicate) {
  if (!MatrixObject_Check(reinterpret_cast<PyObject *>(self))) {
    return 0;
  }
  if (Mathutils_task_matrix_owned(self)) {
    if (Mathutils_task_matrix_valid(self)) {
      return 0;
    }
    if (!predicate) {
      PyErr_SetString(PyExc_ReferenceError,
                      "Matrix is outside its owning script scope");
    }
    return -1;
  }
  if (current) {
    if (!predicate) {
      PyErr_SetString(
          PyExc_TypeError,
          "Unclassified Matrix access is not admitted in this script");
    }
    return -1;
  }
  return 0;
}
