/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_execution_probe.hh"

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;

bool outcome(PyObject *batch, int index, PyObject *exception) {
  PyObject *rows = PyDict_GetItemString(batch, "tasks");
  PyObject *row = PyList_GET_ITEM(rows, index);
  PyObject *error = PyDict_GetItemString(row, "error");
  return PyErr_GivenExceptionMatches(error, exception) &&
         PyDict_GetItemString(row, "result") == Py_None &&
         PyLong_AsUnsignedLongLong(
             PyDict_GetItemString(row, "python_execution_events")) > 2;
}

bool deadline_checks(const BPYTaskScript &prototype, PyObject *bindings,
                     PyObject *sentinel) {
  BPYTaskScript script = prototype;
  script.bindings = bindings;
  script.checkpoint = {};
  script.filename = "<mixar-running-deadline>";
  const char *sources[] = {
      "sentinel[0] = 1\nwhile True: pass\n",
      "def spin():\n    while True:\n        pass\n"
      "sentinel[0] = 1\ntry:\n    spin()\nfinally:\n    sentinel[1] = 1\n",
      "sentinel[0] = 1\ntry:\n    while True:\n        pass\n"
      "except TimeoutError:\n    sentinel[1] = 1\n__result__ = 'caught'\n",
  };
  for (const char *source : sources) {
    if (PyList_SetItem(sentinel, 0, PyLong_FromLong(0)) < 0 ||
        PyList_SetItem(sentinel, 1, PyLong_FromLong(0)) < 0) {
      return false;
    }
    script.source = source;
    BPYTaskScriptPolicy policy{nullptr, Clock::now() + 100ms};
    const auto started = Clock::now();
    PyObject *batch = BPY_task_scripts_run({script}, policy);
    if (!batch) {
      return false;
    }
    bool valid = outcome(batch, 0, PyExc_TimeoutError) &&
                 PyLong_AsLong(PyList_GET_ITEM(sentinel, 0)) == 1 &&
                 Clock::now() - started < 3s;
    if (source != sources[0]) {
      valid &= PyLong_AsLong(PyList_GET_ITEM(sentinel, 1)) == 1;
    }
    if (!valid) {
      PyErr_Format(PyExc_AssertionError,
                   "Running deadline failed for source %s; batch=%R sentinel=%R",
                   source, batch, sentinel);
      Py_DECREF(batch);
      return false;
    }
    Py_DECREF(batch);
  }
  return true;
}

bool cancellation_check(const BPYTaskScript &prototype, PyObject *bindings,
                        PyObject *sentinel) {
  std::vector<BPYTaskScript> scripts(2, prototype);
  for (auto &script : scripts) {
    script.bindings = bindings;
    script.checkpoint = {};
  }
  scripts[0].source = "try:\n    ready.set()\n    while True:\n        pass\n"
                      "finally:\n    sentinel[1] = 2\n";
  scripts[1].source = "assert ready.wait(2)\nraise ValueError('cancel-peer')\n";
  std::atomic<bool> cancelled = false;
  BPYTaskScriptPolicy policy{&cancelled, Clock::now() + 5s};
  policy.on_failure = [](void *data) {
    static_cast<std::atomic<bool> *>(data)->store(true);
  };
  policy.failure_data = &cancelled;
  const auto started = Clock::now();
  PyObject *batch = BPY_task_scripts_run(scripts, policy);
  if (!batch) {
    return false;
  }
  const bool valid = outcome(batch, 0, PyExc_InterruptedError) &&
                     outcome(batch, 1, PyExc_ValueError) &&
                     PyLong_AsLong(PyList_GET_ITEM(sentinel, 1)) == 2 &&
                     Clock::now() - started < 3s;
  if (!valid) {
    PyErr_Format(PyExc_AssertionError, "Running cancellation failed; batch=%R sentinel=%R",
                 batch, sentinel);
  }
  Py_DECREF(batch);
  return valid;
}
} // namespace

bool BPY_task_execution_probe(const BPYTaskScript &prototype) {
  PyThreadState *main = PyThreadState_Get();
  const Py_tracefunc original_trace = main->c_tracefunc;
  PyObject *original_object = Py_XNewRef(main->c_traceobj);
  PyObject *sentinel = Py_BuildValue("[i,i]", 0, 0);
  PyObject *threading = PyImport_ImportModule("threading");
  PyObject *event =
      threading ? PyObject_CallMethod(threading, "Event", nullptr) : nullptr;
  PyObject *bindings =
      sentinel && event
          ? Py_BuildValue("{s:O,s:O}", "sentinel", sentinel, "ready", event)
          : nullptr;
  const bool passed = bindings &&
                      deadline_checks(prototype, bindings, sentinel) &&
                      cancellation_check(prototype, bindings, sentinel) &&
                      main->c_tracefunc == original_trace &&
                      main->c_traceobj == original_object;
  Py_XDECREF(bindings);
  Py_XDECREF(event);
  Py_XDECREF(threading);
  Py_XDECREF(sentinel);
  Py_XDECREF(original_object);
  if (!passed && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError,
                    "Running Python cancellation/deadline checks failed");
  }
  return passed;
}
