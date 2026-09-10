/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_vertex_probe.hh"

namespace {
bool execute(PyObject *globals, const char *source) {
  PyObject *result = PyRun_String(source, Py_file_input, globals, globals);
  const bool valid = result != nullptr;
  Py_XDECREF(result);
  return valid;
}
constexpr const char *setup = R"PY(
import threading
ready, finished = threading.Event(), threading.Event()
holder = []
created_vertices = len(mesh.vertices) == 0
if created_vertices:
    mesh.vertices.add(2)
assert len(mesh.vertices) >= 2
original = tuple(mesh.vertices[0].co)
)PY";
constexpr const char *owner_source = R"PY(
from array import array
first = mesh.vertices[0]
assert first.index == 0
co = first.co
try:
    class SameComponent:
        def __float__(self):
            first.co = (original[0]+5, original[1], original[2])
            return original[0]+1
    try:
        co.x = SameComponent()
    except BlockingIOError:
        pass
    else:
        raise AssertionError('Stale component overwrite was accepted')
    actual = tuple(first.co)
    expected = tuple(array('f', (original[0]+5, original[1], original[2])))
    assert actual == expected, ('CAS preservation', original, actual, expected)
    first.co = original
    co = first.co
    class OtherComponent:
        def __float__(self):
            first.co = (original[0], original[1]+7, original[2])
            return original[0]+2
    co.x = OtherComponent()
    actual = tuple(first.co)
    expected = tuple(array('f', (original[0]+2, original[1]+7, original[2])))
    assert actual == expected, ('Other component', original, actual, expected)
    class ClearsInput:
        def __float__(self):
            values.clear()
            return original[0]+3
    values = [ClearsInput(), original[1]+4, original[2]+5]
    first.co = values
    assert values == []
    assert tuple(first.co) == tuple(array('f', (original[0]+3, original[1]+4, original[2]+5)))
    try:
        memoryview(co)
    except BufferError:
        pass
    else:
        raise AssertionError('Vertex coordinate storage escaped')
    try:
        type(first).unexpected = 1
    except TypeError:
        pass
    else:
        raise AssertionError('Vertex token type was mutable')
    try:
        type(first)()
    except TypeError:
        pass
    else:
        raise AssertionError('A vertex without a token was constructed')
finally:
    first.co = original
iterator = iter(mesh.vertices)
assert next(iterator).index == 0
holder.extend((first, co, iterator))
ready.set()
assert finished.wait(5)
assert next(iterator).index == 1
__result__ = 1
)PY";
constexpr const char *foreign_source = R"PY(
try:
    assert ready.wait(5)
    vertex, view, iterator = holder
    assert not view.is_valid
    for action in [lambda: vertex.index, lambda: vertex.co, lambda: view[0], lambda: next(iterator),
                   lambda: setattr(vertex, 'co', (0, 0, 0)),
                   lambda: setattr(view, 'x', 999)]:
        try:
            action()
        except ReferenceError:
            pass
        else:
            raise AssertionError('Foreign task vertex/view was accepted')
finally:
    finished.set()
__result__ = 2
)PY";
constexpr const char *verify = R"PY(
vertex, view, iterator = holder
assert not view.is_valid
for action in [lambda: vertex.index, lambda: vertex.co, lambda: view[0], lambda: next(iterator),
               lambda: setattr(vertex, 'co', (0, 0, 0))]:
    try:
        action()
    except ReferenceError:
        pass
    else:
        raise AssertionError('Expired task vertex/view was accepted')
assert tuple(mesh.vertices[0].co) == original
)PY";
} // namespace
bool BPY_task_vertex_probe(const BPYTaskScript &prototype) {
  PyObject *globals = Py_BuildValue("{s:O}", "mesh", prototype.mesh);
  if (!globals) {
    return false;
  }
  bool valid = execute(globals, setup);
  if (valid) {
    std::vector<BPYTaskScript> scripts(2, prototype);
    for (int i = 0; i < 2; ++i) {
      scripts[i].bindings = globals;
      scripts[i].checkpoint = {};
      scripts[i].filename =
          "<mixar-vertex-ownership-" + std::to_string(i) + ">";
      scripts[i].source = i == 0 ? owner_source : foreign_source;
    }
    PyObject *batch = BPY_task_scripts_run(
        scripts,
        {nullptr, std::chrono::steady_clock::now() + std::chrono::seconds(10)});
    valid = batch != nullptr;
    for (int i = 0; valid && i < 2; ++i) {
      PyObject *row = PyList_GET_ITEM(PyDict_GetItemString(batch, "tasks"), i);
      PyObject *error = PyDict_GetItemString(row, "error");
      valid = error == Py_None &&
              PyLong_AsLong(PyDict_GetItemString(row, "result")) == i + 1;
      if (error != Py_None) {
        PyErr_SetRaisedException(Py_NewRef(error));
      }
    }
    Py_XDECREF(batch);
    valid = valid && execute(globals, verify);
    PyObject *error = PyErr_GetRaisedException();
    const bool restored =
        execute(globals, "mesh.vertices[0].co = original\nif "
                         "created_vertices:\n    mesh.clear_geometry()\n");
    if (error) {
      PyErr_SetRaisedException(error);
    }
    valid = valid && restored;
  }
  Py_DECREF(globals);
  return valid;
}
