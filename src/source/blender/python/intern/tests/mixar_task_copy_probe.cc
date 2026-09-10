/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_copy_probe.hh"

namespace {
bool execute(PyObject *globals, const char *source) {
  PyObject *result = PyRun_String(source, Py_file_input, globals, globals);
  const bool valid = result != nullptr;
  Py_XDECREF(result);
  return valid;
}
constexpr const char *owner = R"PY(
import bpy
mesh_copy, object_copy = mesh.copy, obj.copy
for method in (mesh_copy, object_copy):
    try:
        method('name')
    except TypeError:
        pass
    else:
        raise AssertionError('Copy accepted a positional argument')
holder.extend((mesh_copy, object_copy))
ready.set()
assert finished.wait(5)
duplicate = object_copy()
assert duplicate.data is mesh
bpy.context.scene.collection.objects.link(duplicate)
# Object adoption adds a newer Mesh scope for the same Mesh. Earlier cached
# copy methods must still resolve against their original live root token.
independent = mesh_copy()
if len(independent.vertices) == 0:
    independent.vertices.add(1)
independent.vertices[0].co = (10, 20, 30)
__result__ = 1
)PY";
constexpr const char *foreign = R"PY(
try:
    assert ready.wait(5)
    for method in holder:
        try:
            method()
        except ReferenceError:
            pass
        else:
            raise AssertionError('Foreign copy method was accepted')
finally:
    finished.set()
__result__ = 2
)PY";
} // namespace

bool BPY_task_copy_probe(const BPYTaskScript &prototype) {
  PyObject *globals = Py_BuildValue("{s:O,s:O}", "mesh", prototype.mesh, "obj",
                                    prototype.active_object);
  if (!globals) {
    return false;
  }
  bool valid = execute(globals, R"PY(
import threading
ready, finished = threading.Event(), threading.Event()
holder = []
original = [tuple(v.co) for v in mesh.vertices]
)PY");
  if (valid) {
    std::vector<BPYTaskScript> scripts(2, prototype);
    for (int i = 0; i < 2; ++i) {
      scripts[i].bindings = globals;
      scripts[i].allow_creation = true;
      scripts[i].checkpoint = {};
      scripts[i].filename = "<mixar-copy-ownership-" + std::to_string(i) + ">";
      scripts[i].source = i ? foreign : owner;
    }
    PyObject *batch = BPY_task_scripts_run(
        scripts,
        {nullptr, std::chrono::steady_clock::now() + std::chrono::seconds(10)});
    valid = batch && PyDict_SetItemString(globals, "batch", batch) == 0;
    Py_XDECREF(batch);
  }
  if (valid) {
    valid = execute(globals, R"PY(
import bpy
for index, row in enumerate(batch['tasks']):
    if row['error'] is not None:
        raise row['error']
    assert row['result'] == index + 1
assert len(batch['tasks'][0]['created_ids']) == 2
assert not batch['tasks'][1]['created_ids']
assert [tuple(v.co) for v in mesh.vertices] == original
for method in holder:
    try:
        method()
    except ReferenceError:
        pass
    else:
        raise AssertionError('Expired copy method was accepted')
objects = [v for v in batch['tasks'][0]['created_ids'] if isinstance(v, bpy.types.Object)]
meshes = [v for v in batch['tasks'][0]['created_ids'] if isinstance(v, bpy.types.Mesh)]
assert len(objects) == len(meshes) == 1
assert objects[0].data is mesh and tuple(meshes[0].vertices[0].co) == (10, 20, 30)
for value in objects:
    bpy.data.objects.remove(value, do_unlink=True)
for value in meshes:
    bpy.data.meshes.remove(value)
)PY");
  }
  Py_DECREF(globals);
  return valid;
}
