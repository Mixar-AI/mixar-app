/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_roots_probe.hh"
#include "../bpy_rna.hh"
#include "BKE_mixar_task_lifetime.hh"
#include <chrono>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
constexpr const char *setup = R"PY(
import bpy
from array import array
pairs, created_meshes, created_objects = [], [], []
for i in range(10):
    pair = []
    for j in range(2):
        mesh = bpy.data.meshes.new('__mixar_multi_root')
        created_meshes.append(mesh)
        obj = bpy.data.objects.new('__mixar_multi_root', mesh)
        created_objects.append(obj)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = (i, j, 0)
        pair.append((obj, mesh, mesh.vertices))
    pairs.append(pair)
)PY";
constexpr const char *program = R"PY(
import bpy
from array import array
from mathutils import Matrix
assert bpy.context.active_object is a
assert a.data is ma and b.data is mb
va, vb = a.location, b.location
get_a, get_b = ma.vertices.foreach_get, mb.vertices.foreach_get
set_b = mb.vertices.foreach_set
add_b = mb.vertices.add
ta, tb = ma.transform, mb.transform
assert len(ma.vertices) == len(mb.vertices) == 0
ma.from_pydata([(0,0,0), (1,0,0), (0,1,0)], [], [(0,1,2)])
assert len(ma.vertices) == 3 and len(mb.vertices) == 0
add_b(count=3)
set_b('co', array('f', [2,0,0, 3,0,0, 2,1,0]))
va.x += 0.25
vb.y += 0.5
va.z = 0.75
vb.z = 1.25
for _ in range(16):
    ta(Matrix.Translation((0.125, 0, 0)))
    tb(Matrix.Translation((0.25, 0, 0)))
for getter, expected in ((get_a, [2,0,0, 3,0,0, 2,1,0]),
                         (get_b, [6,0,0, 7,0,0, 6,1,0])):
    values = array('f', [0]) * 9
    getter('co', values)
    assert values == array('f', expected)
assert tuple(va) == (index + 0.25, 0, 0.75)
assert tuple(vb) == (index, 1.5, 1.25)
assert bpy.context.active_object is a
for action in (lambda: foreign.location, lambda: foreign.data, lambda: foreign_mesh.vertices):
    try:
        action()
    except RuntimeError:
        pass
    else:
        raise AssertionError('Undeclared root was accessible')
__result__ = (va, vb)
)PY";
constexpr const char *shared_program = R"PY(
from mathutils import Matrix
assert a.data is ma and b.data is mb
for view in old_views:
    assert not view.is_valid
    try:
        view.x = 9
    except ReferenceError:
        pass
    else:
        raise AssertionError('Previous root view became valid in a new batch')
ta, tb = ma.transform, mb.transform
for _ in range(20):
    tb(Matrix.Translation((0.25, 0, 0)))
    ta(Matrix.Translation((0.125, 0, 0)))
__result__ = 1
)PY";

bool succeeded(PyObject *batch) {
  if (!batch) {
    return false;
  }
  PyObject *rows = PyDict_GetItemString(batch, "tasks");
  for (Py_ssize_t i = 0; i < PyList_GET_SIZE(rows); ++i) {
    PyObject *error = PyDict_GetItemString(PyList_GET_ITEM(rows, i), "error");
    if (error != Py_None) {
      PyErr_SetRaisedException(Py_NewRef(error));
      return false;
    }
  }
  return true;
}

bool execute(PyObject *globals, const char *source) {
  PyObject *result = PyRun_String(source, Py_file_input, globals, globals);
  Py_XDECREF(result);
  return result != nullptr;
}

BPYTaskScriptRoot root(PyObject *triple) {
  PyObject *mesh = PyTuple_GET_ITEM(triple, 1);
  const auto *ptr = reinterpret_cast<BPy_StructRNA *>(mesh);
  return {mesh, PyTuple_GET_ITEM(triple, 2), PyTuple_GET_ITEM(triple, 0),
          BKE_mixar_task_publish(*ptr->ptr->owner_id)};
}

bool preflight_checks(const std::vector<BPYTaskScript> &original) {
  PyObject *sentinel = PyList_New(0);
  if (!sentinel) {
    return false;
  }
  for (int test = 0; test < 5; ++test) {
    auto scripts = original;
    bool valid = true;
    for (auto &script : scripts) {
      script.source = "sentinel.append(1)\n";
      valid &= PyDict_SetItemString(script.bindings, "sentinel", sentinel) == 0;
    }
    auto &last = scripts.back();
    auto &extra = last.additional_roots[0];
    if (test == 0) {
      extra.collection = last.collection;
    } else if (test == 1) {
      extra.handle = last.handle;
    } else if (test == 2) {
      extra.object = last.active_object;
    } else if (test == 3) {
      last.additional_roots.resize(64, extra);
    } else {
      extra.mesh = Py_None;
    }
    PyObject *batch =
        valid ? BPY_task_scripts_run(scripts, {nullptr, Clock::now() + 5s})
              : nullptr;
    valid &= !batch &&
             PyErr_ExceptionMatches(test == 4 ? PyExc_TypeError
                                              : PyExc_ValueError) &&
             PyList_GET_SIZE(sentinel) == 0;
    Py_XDECREF(batch);
    if (!valid) {
      PyErr_Clear();
      PyErr_SetString(
          PyExc_AssertionError,
          "Additional root preflight did not fail before execution");
      Py_DECREF(sentinel);
      return false;
    }
    PyErr_Clear();
  }
  Py_DECREF(sentinel);
  return true;
}

bool alias_and_limit(PyObject *globals, const BPYTaskScript &prototype) {
  if (!execute(globals, R"PY(
a, ma, ca = pairs[0][0]
b, mb, cb = pairs[0][1]
b.data = ma
pairs[0][1] = (b, ma, b.data.vertices)
)PY")) {
    return false;
  }
  auto script = prototype;
  auto b = root(PyList_GET_ITEM(
      PyList_GET_ITEM(PyDict_GetItemString(globals, "pairs"), 0), 1));
  script.additional_roots = {b};
  if (PyDict_SetItemString(script.bindings, "mb", b.mesh) < 0 ||
      PyDict_SetItemString(script.bindings, "ca", script.collection) < 0) {
    return false;
  }
  script.source = R"PY(
from array import array
from mathutils import Matrix
assert a.data is ma and b.data is ma
values, other = array('f', [0]) * 9, array('f', [0]) * 9
ca.foreach_get('co', values)
ma.vertices.foreach_get('co', other)
assert values == other and values[0] == 27
ca.foreach_set('co', values)
ma.transform(Matrix.Identity(4))
a.location.y += 0.125
b.location.y += 0.25
__result__ = 1
)PY";
  PyObject *batch =
      BPY_task_scripts_run({script}, {nullptr, Clock::now() + 5s});
  bool valid = succeeded(batch);
  Py_XDECREF(batch);
  if (!valid) {
    return false;
  }
  while (script.additional_roots.size() < 63) {
    script.additional_roots.push_back(
        {script.mesh, script.collection, nullptr, script.handle});
  }
  script.source = R"PY(
from mathutils import Matrix
assert a.data is ma and b.data is ma
assert tuple(a.location) == (0.25, 0.125, 0.75)
assert tuple(b.location) == (0, 1.75, 1.25)
ma.transform(Matrix.Identity(4))
__result__ = 1
)PY";
  batch = BPY_task_scripts_run({script}, {nullptr, Clock::now() + 5s});
  valid = succeeded(batch) && execute(globals, R"PY(
assert b.data is a.data
assert tuple(a.location) == (0.25, 0.125, 0.75)
assert tuple(b.location) == (0, 1.75, 1.25)
)PY");
  Py_XDECREF(batch);
  return valid;
}

bool run(PyObject *globals, const BPYTaskScript &prototype) {
  PyObject *pairs = PyDict_GetItemString(globals, "pairs");
  std::vector<BPYTaskScript> scripts(10, prototype);
  std::vector<PyObject *> bindings(10, nullptr), selections(10, nullptr);
  PyObject *batch = nullptr;
  auto cleanup = [&] {
    Py_XDECREF(batch);
    for (int i = 0; i < 10; ++i) {
      Py_XDECREF(bindings[i]);
      Py_XDECREF(selections[i]);
    }
  };
  for (int i = 0; i < 10; ++i) {
    PyObject *pair = PyList_GET_ITEM(pairs, i);
    auto a = root(PyList_GET_ITEM(pair, 0));
    auto b = root(PyList_GET_ITEM(pair, 1));
    auto foreign =
        root(PyList_GET_ITEM(PyList_GET_ITEM(pairs, (i + 1) % 10), 0));
    bindings[i] =
        Py_BuildValue("{s:O,s:O,s:O,s:O,s:i,s:O,s:O}", "a", a.object, "b",
                      b.object, "ma", a.mesh, "mb", b.mesh, "index", i,
                      "foreign", foreign.object, "foreign_mesh", foreign.mesh);
    selections[i] = PyTuple_Pack(1, a.object);
    if (!bindings[i] || !selections[i]) {
      cleanup();
      return false;
    }
    auto &script = scripts[i];
    script.source = program;
    script.filename = "<mixar-multiple-roots-" + std::to_string(i) + ">";
    script.bindings = bindings[i];
    script.mesh = a.mesh;
    script.collection = a.collection;
    script.handle = a.handle;
    script.active_object = a.object;
    script.selection = selections[i];
    script.checkpoint = {};
    script.additional_roots = {b};
  }
  if (!preflight_checks(scripts)) {
    cleanup();
    return false;
  }
  auto policy = BPYTaskScriptPolicy{nullptr, Clock::now() + 10s};
  batch = BPY_task_scripts_run(scripts, policy);
  bool valid = succeeded(batch);
  if (valid) {
    valid = execute(globals, R"PY(
for i, ((a, ma, _), (b, mb, _)) in enumerate(pairs):
    assert tuple(a.location) == (i + 0.25, 0, 0.75)
    assert tuple(b.location) == (i, 1.5, 1.25)
    assert len(ma.polygons) == 1 and len(mb.polygons) == 0
)PY");
  }
  if (!valid) {
    cleanup();
    return false;
  }
  PyObject *old_views = PyDict_GetItemString(
      PyList_GET_ITEM(PyDict_GetItemString(batch, "tasks"), 0), "result");
  if (PyDict_SetItemString(bindings[0], "old_views", old_views) < 0) {
    cleanup();
    return false;
  }
  Py_CLEAR(batch);
  for (auto &script : scripts) {
    script = scripts[0];
    script.source = shared_program;
  }
  policy.deadline = Clock::now() + 10s;
  batch = BPY_task_scripts_run(scripts, policy);
  valid = succeeded(batch) && execute(globals, R"PY(
a, ma, _ = pairs[0][0]
b, mb, _ = pairs[0][1]
for mesh, expected in ((ma, [27,0,0, 28,0,0, 27,1,0]),
                       (mb, [56,0,0, 57,0,0, 56,1,0])):
    values = array('f', [0]) * 9
    mesh.vertices.foreach_get('co', values)
    assert values == array('f', expected)
assert tuple(a.location) == (0.25, 0, 0.75)
assert tuple(b.location) == (0, 1.5, 1.25)
)PY");
  if (valid) {
    valid = alias_and_limit(globals, scripts[0]);
  }
  cleanup();
  return valid;
}
} // namespace

bool BPY_task_roots_probe(const BPYTaskScript &prototype) {
  PyObject *globals = PyDict_New();
  if (!globals) {
    return false;
  }
  bool valid = false;
  try {
    valid = execute(globals, setup) && run(globals, prototype);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  PyObject *error = PyErr_GetRaisedException();
  if (!execute(globals, R"PY(
for obj in globals().get('created_objects', []):
    bpy.data.objects.remove(obj, do_unlink=True)
for mesh in globals().get('created_meshes', []):
    bpy.data.meshes.remove(mesh)
)PY")) {
    valid = false;
    PyObject *cleanup_error = PyErr_GetRaisedException();
    PyException_SetContext(cleanup_error, error);
    error = cleanup_error;
  }
  Py_DECREF(globals);
  PyErr_SetRaisedException(error);
  return valid;
}
