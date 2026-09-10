/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_context_dispatch.hh"
#include "bpy_task_context.hh"
#include <utility>

PyObject *
BPY_task_context_dispatch(BPYTaskMainDispatcher &dispatcher, uint64_t epoch,
                          blender::mixar::parallel::NativeHandle owner,
                          std::function<PyObject *()> action,
                          std::initializer_list<PyObject *> keepalive,
                          std::chrono::steady_clock::time_point deadline,
                          const std::atomic<bool> *cancelled, unsigned changes) {
  PyObject *snapshot = BPY_task_context_capture();
  if (!snapshot) {
    return nullptr;
  }
  // A single immutable envelope owns both context inputs and callback captures.
  // Queued withdrawal may return before Main removes the request; that request
  // retains the envelope until its own attached, lock-free destruction.
  PyObject *envelope = PyTuple_New(keepalive.size() + 1);
  if (!envelope) {
    Py_DECREF(snapshot);
    return nullptr;
  }
  PyTuple_SET_ITEM(envelope, 0, snapshot);
  Py_ssize_t index = 1;
  for (PyObject *object : keepalive) {
    PyTuple_SET_ITEM(envelope, index++, Py_NewRef(object ? object : Py_None));
  }
  auto *journal = blender::mixar::parallel::TaskChangeScope::current();
  PyObject *result = nullptr;
  try {
    result = dispatcher.invoke(
        epoch, owner,
        [snapshot, journal, owner, changes, action = std::move(action)] {
          return BPY_task_context_call(snapshot, [&] {
            // Only actions that actually enter Main are marked. Queued
            // withdrawal has no effect. Conservatively include partial errors.
            if (journal && owner && changes != blender::mixar::parallel::NoChange &&
                !journal->try_record(owner, changes)) {
              PyErr_SetString(PyExc_RuntimeError,
                              "Task change journal cannot admit this Main action");
              return static_cast<PyObject *>(nullptr);
            }
            return action();
          });
        },
        {envelope}, deadline, cancelled);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  PyObject *error = PyErr_GetRaisedException();
  Py_DECREF(envelope);
  PyErr_SetRaisedException(error);
  return result;
}
