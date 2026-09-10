/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_scene_only_probe.hh"
#include <chrono>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
constexpr const char *program = R"PY(
import bpy, sys
from mathutils import Matrix
assert bpy.context.scene is expected_scene
assert bpy.context.active_object is None
assert bpy.context.selected_objects == []
def assign():
    foreign['__mixar_admission_probe'] = 1
def erase():
    del foreign['__mixar_admission_probe']
actions = (
    lambda: foreign.name, lambda: foreign.vertices, lambda: foreign['missing'],
    assign, erase, lambda: 'missing' in foreign,
    lambda: str(foreign), lambda: repr(foreign), lambda: hash(foreign),
    lambda: foreign == foreign, lambda: collection == collection,
    lambda: len(collection), lambda: bool(collection), lambda: collection[0],
    lambda: iter(collection), lambda: next(cached_iter),
    lambda: cached_get('co', []), lambda: cached_pointer(),
    lambda: cached_transform(Matrix.Identity(4)), lambda: repr(cached_transform),
    lambda: bpy.data.meshes, lambda: expected_scene.name,
)
checks = 0
for disable_trace in (False, True):
    if disable_trace:
        sys.settrace(None)
    for action in actions:
        try:
            action()
        except RuntimeError:
            checks += 1
        else:
            raise AssertionError('Scene-only script reached undeclared RNA')
    assert bpy.context.scene is expected_scene
    assert bpy.context.active_object is None
    assert bpy.context.selected_objects == []
assert Matrix.Identity(4).is_valid
assert sum(range(1000)) == 499500
__result__ = checks
)PY";

bool check_batch(PyObject *batch, int expected) {
  if (!batch) {
    return false;
  }
  PyObject *rows = PyDict_GetItemString(batch, "tasks");
  for (Py_ssize_t i = 0; i < PyList_GET_SIZE(rows); ++i) {
    PyObject *row = PyList_GET_ITEM(rows, i);
    PyObject *error = PyDict_GetItemString(row, "error");
    if (error != Py_None) {
      PyErr_SetRaisedException(Py_NewRef(error));
      return false;
    }
    if (PyLong_AsLong(PyDict_GetItemString(row, "result")) != expected) {
      PyErr_SetString(PyExc_AssertionError, "Unexpected scene-only result");
      return false;
    }
  }
  return true;
}

bool run(const BPYTaskScript &prototype, PyObject *bindings) {
  auto script = prototype;
  script.mesh = nullptr;
  script.collection = nullptr;
  script.handle = {};
  script.additional_roots.clear();
  script.active_object = Py_None;
  script.selection = nullptr;
  script.checkpoint = {};
  script.bindings = bindings;
  script.filename = "<mixar-scene-only>";
  script.source = program;
  auto policy = BPYTaskScriptPolicy{nullptr, Clock::now() + 10s};
  PyObject *batch =
      BPY_task_scripts_run(std::vector<BPYTaskScript>(10, script), policy);
  bool valid =
      check_batch(batch, 44) &&
      PyLong_AsLong(PyDict_GetItemString(batch, "main_dispatch_executed")) == 0;
  Py_XDECREF(batch);
  if (!valid) {
    return false;
  }
  // No primary root, but an explicit additional root may authorize real bpy.
  script.additional_roots = {{prototype.mesh, prototype.collection,
                              prototype.active_object, prototype.handle}};
  script.active_object = prototype.active_object;
  script.source = R"PY(
from mathutils import Matrix
assert foreign.name == original_name
assert len(foreign.vertices) == original_count
foreign.transform(Matrix.Identity(4))
__result__ = 1
)PY";
  batch = BPY_task_scripts_run({script}, {nullptr, Clock::now() + 5s});
  valid = check_batch(batch, 1);
  Py_XDECREF(batch);
  if (!valid) {
    return false;
  }
  script.additional_roots.clear();
  script.active_object = Py_None;
  script.source = "sentinel.append(1)\n";
  for (int test = 0; test < 3; ++test) {
    auto invalid = script;
    if (test == 0) {
      invalid.scene = nullptr;
    } else if (test == 1) {
      invalid.collection = prototype.collection;
    } else {
      invalid.handle = prototype.handle;
    }
    batch = BPY_task_scripts_run({invalid}, {nullptr, Clock::now() + 5s});
    valid = !batch && PyErr_ExceptionMatches(PyExc_ValueError) &&
            PyList_GET_SIZE(PyDict_GetItemString(bindings, "sentinel")) == 0;
    Py_XDECREF(batch);
    if (!valid) {
      PyErr_Clear();
      PyErr_SetString(PyExc_AssertionError,
                      "Invalid scene-only specification executed");
      return false;
    }
    PyErr_Clear();
  }
  return true;
}
} // namespace

bool BPY_task_scene_only_probe(const BPYTaskScript &prototype) {
  PyObject *bindings =
      Py_BuildValue("{s:O,s:O,s:O}", "foreign", prototype.mesh, "collection",
                    prototype.collection, "expected_scene", prototype.scene);
  if (!bindings) {
    return false;
  }
  PyObject *prepared = PyRun_String(R"PY(
cached_pointer = foreign.as_pointer
cached_transform = foreign.transform
cached_get = collection.foreach_get
cached_iter = iter(collection)
original_name, original_count = foreign.name, len(collection)
sentinel = []
)PY",
                                    Py_file_input, bindings, bindings);
  bool valid = false;
  try {
    valid = prepared && run(prototype, bindings);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  Py_XDECREF(prepared);
  if (valid) {
    PyObject *restored = PyRun_String(R"PY(
assert foreign.name == original_name and len(collection) == original_count
assert '__mixar_admission_probe' not in foreign
assert cached_pointer() != 0
assert isinstance(repr(foreign), str)
)PY",
                                      Py_file_input, bindings, bindings);
    valid = restored != nullptr;
    Py_XDECREF(restored);
  }
  Py_DECREF(bindings);
  return valid;
}
