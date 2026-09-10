/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_script_internal.hh"

PyObject *BPY_task_scripts_collect(
    const std::vector<std::unique_ptr<BPYTaskPreparedScript>> &tasks,
    double wall, uint64_t main_calls, bool undo_recorded, PyObject *undo_error,
    PyObject *launch_error) {
  PyObject *rows = PyList_New(tasks.size());
  if (!rows) {
    return nullptr;
  }
  for (size_t i = 0; i < tasks.size(); ++i) {
    const auto &task = *tasks[i];
    std::string output;
    try {
      output = task.output->text();
    } catch (const std::bad_alloc &) {
      Py_DECREF(rows);
      return PyErr_NoMemory();
    }
    PyObject *thread =
        task.launched
            ? PyLong_FromUnsignedLongLong(static_cast<unsigned long long>(
                  std::hash<std::thread::id>{}(task.thread)))
            : Py_NewRef(Py_None);
    if (!thread) {
      Py_DECREF(rows);
      return nullptr;
    }
    PyObject *row = Py_BuildValue(
        "{s:n,s:s,s:s,s:O,s:O,s:s#,s:N,s:K,s:K,s:O,s:O}", "task_index",
        Py_ssize_t(i), "filename", task.filename.c_str(), "status",
        !task.launched
            ? "not_started"
            : ((task.error || task.publication_error) ? "error" : "success"),
        "result", task.result ? task.result : Py_None, "error",
        task.error
            ? task.error
            : (task.publication_error ? task.publication_error : Py_None),
        "stdout", output.data(), Py_ssize_t(output.size()), "native_thread_id",
        thread, "conflicts", static_cast<unsigned long long>(task.conflicts),
        "python_execution_events",
        static_cast<unsigned long long>(task.execution_events), "launched",
        task.launched ? Py_True : Py_False, "execution_started",
        task.execution_started ? Py_True : Py_False);
    if (!row) {
      Py_DECREF(rows);
      return nullptr;
    }
    PyObject *created =
        task.creation ? task.creation->receipt() : PyTuple_New(0);
    PyObject *removed =
        task.creation ? task.creation->receipt(true) : PyTuple_New(0);
    const bool ready =
        created && removed &&
        PyDict_SetItemString(row, "created_ids", created) == 0 &&
        PyDict_SetItemString(row, "removed_created_ids", removed) == 0 &&
        PyDict_SetItemString(row, "affected_ids",
                             task.affected ? task.affected : Py_None) == 0 &&
        PyDict_SetItemString(row, "publication_error",
                             task.publication_error ? task.publication_error
                                                    : Py_None) == 0;
    Py_XDECREF(created);
    Py_XDECREF(removed);
    if (!ready) {
      Py_DECREF(row);
      Py_DECREF(rows);
      return nullptr;
    }
    PyList_SET_ITEM(rows, i, row);
  }
  return Py_BuildValue("{s:N,s:d,s:K,s:O,s:O,s:O}", "tasks", rows,
                       "worker_wall_seconds", wall, "main_dispatch_executed",
                       static_cast<unsigned long long>(main_calls),
                       "undo_recorded", undo_recorded ? Py_True : Py_False,
                       "undo_error", undo_error, "launch_error", launch_error);
}
PyObject *BPY_task_launch_exception(std::exception_ptr exception) {
  if (!exception) {
    return Py_NewRef(Py_None);
  }
  try {
    std::rethrow_exception(exception);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  } catch (const std::exception &error) {
    PyErr_SetString(PyExc_RuntimeError, error.what());
  } catch (...) {
    PyErr_SetString(PyExc_RuntimeError, "Unknown native worker launch failure");
  }
  return PyErr_GetRaisedException();
}
