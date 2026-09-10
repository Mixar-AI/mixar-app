/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../../BPY_parallel_diagnostic.hh"
#include "../bpy_task_admission.hh"
#include "../bpy_task_main_frame.hh"
#include "BKE_global.hh"
#include "BLI_threads.h"
#include <Python.h>
#include <chrono>
#include <thread>

/** Fixed diagnostic adapter only. Runtime schedulers call poll once per tick.
 */
PyObject *bpy_mixar_task_frame_call(PyObject *, PyObject *callback) {
  if (!BLI_thread_is_main() || !G.background ||
      !BPY_parallel_diagnostic_active() || BPY_parallel_source_active() ||
      BPY_task_main_frame_busy()) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Frame probe requires fixed diagnostic Main outside frames");
    return nullptr;
  }
  if (!PyCallable_Check(callback)) {
    PyErr_SetString(PyExc_TypeError, "Frame probe requires a callback");
    return nullptr;
  }
  BPYTaskMainFrame frame;
  PyObject *result = nullptr;
  const auto deadline =
      std::chrono::steady_clock::now() + std::chrono::seconds(5);
  try {
    while (!frame.poll([&] {
      BPYTaskHostScope host;
      if (host.enter() || !PyErr_ExceptionMatches(PyExc_RuntimeError)) {
        PyErr_SetString(PyExc_AssertionError, "Frame admitted a nested host");
        return;
      }
      PyErr_Clear();
      BPYTaskBatchScope batch;
      if (batch.enter() || !PyErr_ExceptionMatches(PyExc_RuntimeError)) {
        PyErr_SetString(PyExc_AssertionError, "Frame admitted a nested batch");
        return;
      }
      PyErr_Clear();
      result = PyObject_CallNoArgs(callback);
    })) {
      if (std::chrono::steady_clock::now() >= deadline) {
        PyErr_SetString(PyExc_TimeoutError,
                        "Frame probe could not drain native work");
        return nullptr;
      }
      Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(
          std::chrono::milliseconds(1));
      Py_END_ALLOW_THREADS
    }
  } catch (...) {
    PyErr_SetString(PyExc_RuntimeError, "Frame probe native callback failed");
  }
  return result;
}
