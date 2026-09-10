/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_script_probe.hh"
#include "mixar_task_batch_probe.hh"
#include "mixar_task_changes_probe.hh"
#include "mixar_task_copy_probe.hh"
#include "mixar_task_creation_probe.hh"
#include "mixar_task_execution_probe.hh"
#include "mixar_task_lifecycle_probe.hh"
#include "mixar_task_window_loop_probe.hh"
#include "mixar_task_operator_probe.hh"
#include "mixar_task_roots_probe.hh"
#include "mixar_task_scene_only_probe.hh"
#include "mixar_task_scheduler_probe.hh"
#include "mixar_task_session_probe.hh"
#include "mixar_task_vertex_probe.hh"
#include <chrono>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;

bool checks(const BPYTaskScript &prototype, PyObject *bindings,
            PyObject *sentinel, PyObject *alternate_mesh) {
  std::vector<BPYTaskScript> scripts(2, prototype);
  for (size_t i = 0; i < scripts.size(); ++i) {
    scripts[i].bindings = bindings;
    scripts[i].checkpoint = {};
    scripts[i].filename = "<mixar-script-fault-" + std::to_string(i) + ">";
  }
  scripts[0].source = "sentinel[0] = 1\n";
  scripts[1].source = "this is invalid syntax!!!\n";
  auto policy = BPYTaskScriptPolicy{nullptr, Clock::now() + 5s};
  PyObject *batch = BPY_task_scripts_run(scripts, policy);
  bool valid = !batch && PyErr_ExceptionMatches(PyExc_SyntaxError);
  Py_XDECREF(batch);
  PyErr_Clear();
  valid &= PyLong_AsLong(PyList_GET_ITEM(sentinel, 0)) == 0;
  if (!valid) {
    return false;
  }

  if (alternate_mesh != prototype.mesh) {
    scripts[1].source = "sentinel[0] = 1\n";
    scripts[1].mesh = alternate_mesh;
    batch = BPY_task_scripts_run(scripts, policy);
    valid = !batch && PyErr_ExceptionMatches(PyExc_ValueError);
    Py_XDECREF(batch);
    PyErr_Clear();
    valid &= PyLong_AsLong(PyList_GET_ITEM(sentinel, 0)) == 0;
    scripts[1].mesh = prototype.mesh;
    if (!valid) {
      return false;
    }
  }

  const char *programs[] = {
      "task_owner = 17\nprint('alpha', task_owner, sep='|', end='!', "
      "flush=True)\n__result__ = 42\n",
      "print('before-error')\nraise ValueError('attributed-script-error')\n",
      "print('x' * 65537)\n",
      "__result__ = print\n",
      "assert 'task_owner' not in globals()\n__result__ = 99\n",
  };
  scripts.resize(5, scripts[0]);
  for (size_t i = 0; i < scripts.size(); ++i) {
    scripts[i].filename = "<mixar-script-fault-" + std::to_string(i) + ">";
    scripts[i].source = programs[i];
  }
  batch = BPY_task_scripts_run(scripts, policy);
  if (!batch) {
    return false;
  }
  PyObject *rows = PyDict_GetItemString(batch, "tasks");
  auto field = [&](int index, const char *key) {
    return PyDict_GetItemString(PyList_GET_ITEM(rows, index), key);
  };
  valid =
      PyLong_AsLong(field(0, "result")) == 42 && field(0, "error") == Py_None &&
      PyUnicode_CompareWithASCIIString(field(0, "stdout"), "alpha|17!") == 0 &&
      PyErr_GivenExceptionMatches(field(1, "error"), PyExc_ValueError) &&
      PyUnicode_CompareWithASCIIString(field(1, "stdout"), "before-error\n") ==
          0 &&
      PyErr_GivenExceptionMatches(field(2, "error"), PyExc_BufferError) &&
      PyUnicode_GetLength(field(2, "stdout")) == 0 &&
      PyLong_AsLong(field(4, "result")) == 99 && field(4, "error") == Py_None;
  valid &= field(3, "error") == Py_None && PyCallable_Check(field(3, "result"));
  if (!valid) {
    Py_DECREF(batch);
    return false;
  }
  PyObject *traceback = PyException_GetTraceback(field(1, "error"));
  PyObject *frame =
      traceback ? PyObject_GetAttrString(traceback, "tb_frame") : nullptr;
  PyObject *code = frame ? PyObject_GetAttrString(frame, "f_code") : nullptr;
  PyObject *filename =
      code ? PyObject_GetAttrString(code, "co_filename") : nullptr;
  valid &= filename && PyUnicode_CompareWithASCIIString(
                           filename, "<mixar-script-fault-1>") == 0;
  Py_XDECREF(filename);
  Py_XDECREF(code);
  Py_XDECREF(frame);
  Py_XDECREF(traceback);
  PyObject *late =
      PyObject_CallFunction(field(3, "result"), "s", "late output");
  valid &= !late && PyErr_ExceptionMatches(PyExc_RuntimeError);
  Py_XDECREF(late);
  PyErr_Clear();
  Py_DECREF(batch);
  if (!valid) {
    return false;
  }

  scripts.resize(2);
  scripts[0].source = scripts[1].source = "sentinel[0] = 1\n";
  std::atomic<bool> cancelled = true;
  policy.cancelled = &cancelled;
  for (int which = 0; which < 2; ++which) {
    if (which == 1) {
      cancelled = false;
      policy.deadline = Clock::now() - 1s;
    }
    batch = BPY_task_scripts_run(scripts, policy);
    if (!batch) {
      return false;
    }
    rows = PyDict_GetItemString(batch, "tasks");
    for (int i = 0; i < 2; ++i) {
      valid &= PyErr_GivenExceptionMatches(field(i, "error"),
                                           which == 0 ? PyExc_InterruptedError
                                                      : PyExc_TimeoutError);
    }
    valid &= PyLong_AsLong(PyList_GET_ITEM(sentinel, 0)) == 0;
    Py_DECREF(batch);
  }
  return valid && !PyErr_Occurred();
}
} // namespace

static bool view_scope_checks(const BPYTaskScript &prototype,
                              const char *attribute) {
  if (!prototype.active_object || prototype.active_object == Py_None) {
    return true;
  }
  BPYTaskScript script = prototype;
  script.checkpoint = {};
  script.source =
      std::string(
          "import bpy\n__result__ = getattr(bpy.context.active_object, \"") +
      attribute + "\")\n";
  auto policy = BPYTaskScriptPolicy{nullptr, Clock::now() + 5s};
  PyObject *first = BPY_task_scripts_run({script}, policy);
  if (!first) {
    return false;
  }
  PyObject *row = PyList_GET_ITEM(PyDict_GetItemString(first, "tasks"), 0);
  PyObject *bindings = Py_BuildValue("{s:O,s:s}", "foreign_view",
                                     PyDict_GetItemString(row, "result"),
                                     "attribute", attribute);
  const bool created = PyDict_GetItemString(row, "error") == Py_None;
  Py_DECREF(first);
  if (!bindings || !created) {
    Py_XDECREF(bindings);
    return false;
  }
  script.bindings = bindings;
  script.source = R"PY(
import bpy
assert not foreign_view.is_valid
try:
    memoryview(foreign_view)
except BufferError:
    pass
else:
    raise AssertionError('Expired task view exported raw storage')
replacement = getattr(bpy.context.active_object, attribute)
try:
    foreign_view.owner.__class__ = replacement.owner.__class__
except TypeError:
    pass
assert not foreign_view.is_valid
try:
    foreign_view.x
except ReferenceError:
    pass
else:
    raise AssertionError('A previous task vector became live in a new scope')
try:
    foreign_view.x = 0
except ReferenceError:
    pass
else:
    raise AssertionError('A previous task vector accepted a new-scope write')
if attribute == 'rotation_euler':
    for operation in (lambda: foreign_view.__setitem__(slice(2, 3), [0]),
                      lambda: setattr(foreign_view, 'order', 'ZYX')):
        try:
            operation()
        except ReferenceError:
            pass
        else:
            raise AssertionError('Expired Euler accepted a write')
assert replacement.is_valid
__result__ = 1
)PY";
  PyObject *second = BPY_task_scripts_run({script}, policy);
  bool valid = false;
  if (second) {
    row = PyList_GET_ITEM(PyDict_GetItemString(second, "tasks"), 0);
    valid = PyDict_GetItemString(row, "error") == Py_None &&
            PyLong_AsLong(PyDict_GetItemString(row, "result")) == 1;
    Py_DECREF(second);
  }
  Py_DECREF(bindings);
  return valid;
}

static bool matrix_scope_checks(const BPYTaskScript &prototype) {
  BPYTaskScript script = prototype;
  script.checkpoint = {};
  script.source = R"PY(
from mathutils import Matrix
value = Matrix.Identity(4)
__result__ = (value, value[0], value.col[0], value.translation, value.row, value.col)
)PY";
  auto policy = BPYTaskScriptPolicy{nullptr, Clock::now() + 5s};
  PyObject *first = BPY_task_scripts_run({script}, policy);
  if (!first) {
    return false;
  }
  PyObject *row = PyList_GET_ITEM(PyDict_GetItemString(first, "tasks"), 0);
  const bool created = PyDict_GetItemString(row, "error") == Py_None;
  PyObject *module = created ? PyImport_ImportModule("mathutils") : nullptr;
  PyObject *type = module ? PyObject_GetAttrString(module, "Matrix") : nullptr;
  PyObject *unclassified =
      type ? PyObject_CallMethod(type, "Identity", "i", 4) : nullptr;
  PyObject *rna =
      prototype.active_object && prototype.active_object != Py_None
          ? PyObject_GetAttrString(prototype.active_object, "matrix_world")
          : Py_NewRef(Py_None);
  PyObject *bindings =
      unclassified && rna
          ? Py_BuildValue("{s:O,s:O,s:O,s:O}", "foreign",
                          PyDict_GetItemString(row, "result"), "unclassified",
                          unclassified, "rna_matrix", rna, "mesh",
                          prototype.mesh)
          : nullptr;
  Py_XDECREF(rna);
  Py_XDECREF(unclassified);
  Py_XDECREF(type);
  Py_XDECREF(module);
  Py_DECREF(first);
  if (!bindings) {
    return false;
  }
  script.bindings = bindings;
  script.source = R"PY(
from mathutils import Matrix
for value in foreign[:4]:
    assert not value.is_valid
    try:
        memoryview(value)
    except (ReferenceError if isinstance(value, Matrix) else BufferError):
        pass
    else:
        raise AssertionError('Expired Matrix storage escaped')
    try:
        value[0]
    except ReferenceError:
        pass
    else:
        raise AssertionError('Expired Matrix/view was readable')
    try:
        value[0] = (1, 0, 0, 0) if isinstance(value, Matrix) else 1
    except ReferenceError:
        pass
    else:
        raise AssertionError('Expired Matrix/view was writable')
for action in (foreign[0].copy, foreign[0].freeze, foreign[0].resize_4x4,
               lambda: mesh.transform(foreign[0]), lambda: len(foreign[0]),
               lambda: foreign[0][:0], lambda: foreign[0].is_frozen,
               lambda: foreign[0].is_wrapped, lambda: foreign[0].row,
               lambda: foreign[0].col, lambda: foreign[0].owner):
    try:
        action()
    except ReferenceError:
        pass
    else:
        raise AssertionError('Foreign Matrix crossed scope')
for accessor in foreign[4:]:
    for action in (lambda: len(accessor), lambda: accessor[:0],
                   lambda: accessor[-1], lambda: tuple(accessor),
                   lambda: accessor.__setitem__(-1, (1, 0, 0, 0))):
        try:
            action()
        except ReferenceError:
            pass
        else:
            raise AssertionError('Expired Matrix accessor read mutable metadata')
for value in (unclassified, rna_matrix):
    if value is None:
        continue
    assert not value.is_valid
    for action in (lambda: mesh.transform(value), lambda: Matrix(value), value.copy,
                   value.to_4x4, value.determinant, lambda: memoryview(value),
                   lambda: len(value), lambda: value[:0], lambda: value.is_frozen,
                   lambda: value.row, lambda: value.col):
        try:
            action()
        except TypeError:
            pass
        else:
            raise AssertionError('Unclassified Matrix callback was admitted')
assert Matrix.Identity(4).is_valid
__result__ = 1
)PY";
  PyObject *second = BPY_task_scripts_run({script}, policy);
  bool valid = false;
  if (second) {
    row = PyList_GET_ITEM(PyDict_GetItemString(second, "tasks"), 0);
    valid = PyDict_GetItemString(row, "error") == Py_None &&
            PyLong_AsLong(PyDict_GetItemString(row, "result")) == 1;
    if (!valid && PyDict_GetItemString(row, "error") != Py_None) {
      PyErr_SetRaisedException(Py_NewRef(PyDict_GetItemString(row, "error")));
    }
    Py_DECREF(second);
  }
  Py_DECREF(bindings);
  return valid;
}

namespace {
bool probe_stage(const char *name, bool passed) {
  if (passed) {
    return true;
  }
  PyObject *cause = PyErr_GetRaisedException();
  PyErr_Format(PyExc_AssertionError, "Script runner probe stage %s failed",
               name);
  PyObject *error = PyErr_GetRaisedException();
  if (error) {
    if (cause) {
      PyException_SetCause(error, cause);
    }
    PyErr_SetRaisedException(error);
  } else {
    PyErr_SetRaisedException(cause);
  }
  return false;
}
} // namespace

bool BPY_task_script_probe(const BPYTaskScript &prototype,
                           PyObject *alternate_mesh) {
  PyObject *sentinel = Py_BuildValue("[i]", 0);
  PyObject *bindings =
      sentinel ? Py_BuildValue("{s:O}", "sentinel", sentinel) : nullptr;
  const bool passed =
      bindings &&
      probe_stage("source",
                  checks(prototype, bindings, sentinel, alternate_mesh)) &&
      probe_stage("location", view_scope_checks(prototype, "location")) &&
      probe_stage("euler", view_scope_checks(prototype, "rotation_euler")) &&
      probe_stage("matrix", matrix_scope_checks(prototype)) &&
      probe_stage("execution", BPY_task_execution_probe(prototype)) &&
      probe_stage("roots", BPY_task_roots_probe(prototype)) &&
      probe_stage("scene", BPY_task_scene_only_probe(prototype)) &&
      probe_stage("creation", BPY_task_creation_probe(prototype)) &&
      probe_stage("changes", BPY_task_changes_probe(prototype)) &&
      probe_stage("operator", BPY_task_operator_probe(prototype)) &&
      probe_stage("batch", BPY_task_batch_probe(prototype)) &&
      probe_stage("vertex", BPY_task_vertex_probe(prototype)) &&
      probe_stage("copy", BPY_task_copy_probe(prototype)) &&
      probe_stage("session", BPY_task_session_probe(prototype)) &&
      probe_stage("scheduler", BPY_task_scheduler_probe(prototype)) &&
      probe_stage("lifecycle", BPY_task_lifecycle_probe(prototype)) &&
      probe_stage("window", BPY_task_window_loop_probe(prototype));
  Py_XDECREF(bindings);
  Py_XDECREF(sentinel);
  if (!passed && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError,
                    "Script runner isolation/lifecycle checks failed");
  }
  return passed;
}
