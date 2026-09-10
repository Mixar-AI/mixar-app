/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_execution_probe.hh"
#include <thread>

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
             PyDict_GetItemString(row, "python_execution_events")) > 0;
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

struct FinalizerStop {
  std::atomic<bool> cancelled = false;
  Clock::time_point deadline;
  bool explicit_cancel = false;
  bool armed = false;
};
PyObject *arm_finalizer_stop(PyObject *self, PyObject *) {
  auto *stop = static_cast<FinalizerStop *>(PyCapsule_GetPointer(self, "finalizer-stop"));
  if (!stop) { return nullptr; }
  stop->armed = true;
  if (stop->explicit_cancel) { stop->cancelled.store(true); }
  else {
    Py_BEGIN_ALLOW_THREADS
    std::this_thread::sleep_until(stop->deadline + 1ms);
    Py_END_ALLOW_THREADS
  }
  Py_RETURN_NONE;
}
bool generator_finalization_checks(const BPYTaskScript &prototype) {
  // The stop becomes pending inside a C call on the same source line as the
  // last generator reference release. A stop raised in its close CALL event
  // is ignored by CPython. The bounded loop detects lost tracing without
  // deliberately hanging the owned app on the pre-fix implementation.
  static PyMethodDef method = {"arm_stop", arm_finalizer_stop, METH_NOARGS, nullptr};
  for (const bool explicit_cancel : {false, true}) {
    FinalizerStop stop;
    stop.explicit_cancel = explicit_cancel;
    stop.deadline = Clock::now() + (explicit_cancel ? 3s : 100ms);
    PyObject *capsule = PyCapsule_New(&stop, "finalizer-stop", nullptr);
    PyObject *arm = capsule ? PyCFunction_New(&method, capsule) : nullptr;
    PyObject *sentinel = Py_BuildValue("[i,i]", 0, 0);
    PyObject *bindings = arm && sentinel ?
        Py_BuildValue("{s:O,s:O}", "arm_stop", arm, "sentinel", sentinel) : nullptr;
    BPYTaskScript script = prototype;
    script.bindings = bindings;
    script.checkpoint = {};
    script.filename = "<mixar-generator-finalization-stop>";
    script.source = "sentinel[0] = 0\n"
                    "generator = (value for value in range(2))\n"
                    "next(generator); arm_stop(); generator = None\n"
                    "for value in range(1000):\n    sentinel[0] += 1\n";
    BPYTaskScriptPolicy policy{&stop.cancelled, stop.deadline};
    const auto started = Clock::now();
    PyObject *batch = bindings ? BPY_task_scripts_run({script}, policy) : nullptr;
    const bool passed = batch && stop.armed && Clock::now() - started < 3s &&
        outcome(batch, 0, explicit_cancel ? PyExc_InterruptedError : PyExc_TimeoutError) &&
        PyLong_AsLong(PyList_GET_ITEM(sentinel, 0)) < (explicit_cancel ? 1 : 1000);
    if (!passed && !PyErr_Occurred()) {
      PyErr_Format(PyExc_AssertionError, "Generator close lost execution checks: %R", batch);
    }
    Py_XDECREF(batch);
    Py_XDECREF(bindings);
    Py_XDECREF(sentinel);
    Py_XDECREF(arm);
    Py_XDECREF(capsule);
    if (!passed) { return false; }
  }
  return true;
}

bool weak_callback_checks(const BPYTaskScript &prototype) {
  static PyMethodDef method = {"arm_stop", arm_finalizer_stop, METH_NOARGS, nullptr};
  // This fixture code is deliberately compiled with the SAME filename as the
  // submitted code. Only code-object identity can keep its callbacks outside
  // stop delivery. Real WeakSet callbacks and a Python weakref callback must
  // both complete, even with cancellation/deadline already pending.
  const char *filename = "<mixar-callback-finalization-stop>";
  const char *helper =
      "import weakref\ntracked=weakref.WeakSet()\nreferences=[]\ncallbacks=[0]\n"
      "class Victim: pass\n"
      "def record(reference):\n    callbacks[0] += 1\n"
      "def make_victims():\n"
      "    result=[Victim() for value in range(64)]\n"
      "    for value in result:\n"
      "        tracked.add(value)\n"
      "        references.append(weakref.ref(value,record))\n"
      "    return result\n";
  for (const bool explicit_cancel : {false, true}) {
    PyObject *globals = PyDict_New();
    PyObject *code = globals ? Py_CompileString(helper, filename, Py_file_input) : nullptr;
    PyObject *setup = code && PyDict_SetItemString(globals, "__builtins__", PyEval_GetBuiltins()) == 0 ?
        PyEval_EvalCode(code, globals, globals) : nullptr;
    FinalizerStop stop;
    stop.explicit_cancel = explicit_cancel;
    stop.deadline = Clock::now() + (explicit_cancel ? 3s : 100ms);
    PyObject *capsule = setup ? PyCapsule_New(&stop, "finalizer-stop", nullptr) : nullptr;
    PyObject *arm = capsule ? PyCFunction_New(&method, capsule) : nullptr;
    PyObject *sentinel = Py_BuildValue("[i,i]", 0, 0);
    PyObject *bindings = arm && sentinel ? Py_BuildValue("{s:O,s:O,s:O}",
        "arm_stop", arm, "sentinel", sentinel, "make_victims",
        PyDict_GetItemString(globals, "make_victims")) : nullptr;
    BPYTaskScript script = prototype;
    script.bindings = bindings;
    script.checkpoint = {};
    script.filename = filename;
    script.source = "sentinel[0] = 0\n"
                    "victims = make_victims()\n"
                    "arm_stop(); victims.clear()\n"
                    "for value in range(1000):\n    sentinel[0] += 1\n";
    BPYTaskScriptPolicy policy{&stop.cancelled, stop.deadline};
    const auto started = Clock::now();
    PyObject *batch = bindings ? BPY_task_scripts_run({script}, policy) : nullptr;
    const bool passed = batch && stop.armed && Clock::now() - started < 3s &&
        outcome(batch, 0, explicit_cancel ? PyExc_InterruptedError : PyExc_TimeoutError) &&
        PyLong_AsLong(PyList_GET_ITEM(sentinel, 0)) < (explicit_cancel ? 1 : 1000) &&
        PyObject_Length(PyDict_GetItemString(globals, "tracked")) == 0 &&
        PyLong_AsLong(PyList_GET_ITEM(PyDict_GetItemString(globals, "callbacks"), 0)) == 64;
    if (!passed && !PyErr_Occurred()) {
      PyErr_Format(PyExc_AssertionError, "Internal callback consumed stop: %R", batch);
    }
    Py_XDECREF(batch);
    Py_XDECREF(bindings);
    Py_XDECREF(sentinel);
    Py_XDECREF(arm);
    Py_XDECREF(capsule);
    Py_XDECREF(setup);
    Py_XDECREF(code);
    if (globals) { PyDict_Clear(globals); }
    Py_XDECREF(globals);
    if (!passed) { return false; }
  }
  PySys_WriteStdout("MIXAR_INTERNAL_CALLBACK_STOP_PROBE_PASSED\n");
  return true;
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
                      generator_finalization_checks(prototype) &&
                      weak_callback_checks(prototype) &&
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
