/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_operator_probe.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include <chrono>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
bool execute(PyObject *globals, const char *source) {
  PyObject *result = PyRun_String(source, Py_file_input, globals, globals);
  bool valid = result != nullptr;
  Py_XDECREF(result);
  return valid;
}
constexpr const char *program = R"PY(
import bpy, _bpy
from mathutils import Matrix
op = bpy.ops.mesh.primitive_cube_add if index % 2 == 0 else bpy.ops.mesh.primitive_plane_add
assert bpy.context.active_object is None
assert op(size=1+index*0.125, location=(index%5*3, index//5*3, 0),
          rotation=(0, 0, index*0.025), calc_uvs=True) == {'FINISHED'}
obj = bpy.context.active_object
assert obj is not None and bpy.context.object is obj
assert bpy.context.selected_objects == [obj]
mesh = obj.data
view = obj.location
view.z = index*0.125
for _ in range(4):
    mesh.transform(Matrix.Translation((0.125, 0, 0)))
for action in (lambda: bpy.ops.object.delete(), lambda: _bpy.ops.call('object.delete', {}),
               lambda: op.poll(), lambda: repr(op), lambda: op.get_rna_type(),
               lambda: op.bl_options, lambda: dir(bpy.ops.mesh),
               lambda: op('INVOKE_DEFAULT'), lambda: op('EXEC_DEFAULT', True),
               lambda: op(enter_editmode=True), lambda: op(size=float('nan'))):
    try:
        action()
    except (RuntimeError, TypeError, ValueError):
        pass
    else:
        raise AssertionError('Unadmitted operator entry succeeded')
assert bpy.context.active_object is obj and bpy.context.selected_objects == [obj]
__result__ = (obj, mesh, view)
)PY";
constexpr const char *verify = R"PY(
from array import array
from mathutils import Matrix
assert bpy.context.active_object is before_active
assert set(bpy.context.selected_objects) == set(before_selected)
for index, row in enumerate(batch['tasks']):
    if row['error'] is not None:
        raise row['error']
    assert row['publication_error'] is None
    obj, mesh, view = row['result']
    assert row['created_ids'] == (mesh, obj)
    assert obj.name in bpy.context.scene.objects and obj.data is mesh
    assert not view.is_valid
    op = bpy.ops.mesh.primitive_cube_add if index % 2 == 0 else bpy.ops.mesh.primitive_plane_add
    op(size=1+index*0.125, location=(index%5*3, index//5*3, 0),
       rotation=(0, 0, index*0.025), calc_uvs=True, enter_editmode=False, align='WORLD')
    ref = bpy.context.active_object
    references.append((ref, ref.data))
    ref.location.z = index*0.125
    ref.data.transform(Matrix.Translation((0.5, 0, 0)))
    assert tuple(obj.location) == tuple(ref.location)
    assert tuple(obj.rotation_euler) == tuple(ref.rotation_euler)
    assert tuple(obj.scale) == tuple(ref.scale)
    actual, expected = array('f', [0]) * (len(mesh.vertices)*3), array('f', [0]) * (len(ref.data.vertices)*3)
    mesh.vertices.foreach_get('co', actual)
    ref.data.vertices.foreach_get('co', expected)
    assert actual == expected, index
    assert [tuple(p.vertices) for p in mesh.polygons] == [tuple(p.vertices) for p in ref.data.polygons]
    assert len(mesh.uv_layers) == len(ref.data.uv_layers) == 1
)PY";
constexpr const char *cleanup = R"PY(
for row in globals().get('batch', {}).get('tasks', []):
    for value in reversed(row['created_ids']):
        if isinstance(value, bpy.types.Object):
            bpy.data.objects.remove(value, do_unlink=True)
        elif isinstance(value, bpy.types.Mesh):
            bpy.data.meshes.remove(value)
for obj, mesh in globals().get('references', []):
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)
for obj in bpy.context.selected_objects:
    obj.select_set(False)
for obj in before_selected:
    obj.select_set(True)
bpy.context.view_layer.objects.active = before_active
)PY";
PyObject *run(const BPYTaskScript &prototype) {
  std::vector<BPYTaskScript> scripts(10, prototype);
  std::vector<PyObject *> bindings;
  bindings.reserve(10);
  bool valid = true;
  for (int i = 0; valid && i < 10; ++i) {
    auto &script = scripts[i];
    script.bindings = Py_BuildValue("{s:i}", "index", i);
    bindings.push_back(script.bindings);
    valid = script.bindings != nullptr;
    script.mesh = script.collection = nullptr;
    script.handle = {};
    script.additional_roots.clear();
    script.active_object = Py_None;
    script.selection = nullptr;
    script.allow_creation = true;
    script.checkpoint = {};
    script.source = program;
    script.filename = "<mixar-primitive-" + std::to_string(i) + ">";
  }
  PyObject *batch =
      valid ? BPY_task_scripts_run(scripts, {nullptr, Clock::now() + 15s})
            : nullptr;
  for (auto *value : bindings) {
    Py_XDECREF(value);
  }
  return batch;
}
bool faults(PyObject *globals, const BPYTaskScript &prototype) {
  auto script = prototype;
  script.mesh = script.collection = nullptr;
  script.handle = {};
  script.additional_roots.clear();
  script.active_object = Py_None;
  script.selection = nullptr;
  script.allow_creation = true;
  script.checkpoint = {};
  script.bindings = globals;
  script.filename = "<mixar-operator-fault>";
  std::vector<BPYTaskScript> scripts(3, script);
  scripts[0].source = R"PY(
import bpy
bpy.ops.mesh.primitive_cube_add()
raise ValueError('after-primitive')
)PY";
  scripts[1].source = R"PY(
import bpy
bpy.ops.mesh.primitive_cube_add()
first = bpy.context.active_object
old_selection = bpy.context.selected_objects
bpy.ops.mesh.primitive_plane_add('EXEC_DEFAULT', False)
second = bpy.context.active_object
assert first is not second and old_selection == [first]
assert bpy.context.selected_objects == [second]
first.location.z = 1
second.location.z = 2
assert bpy.context.active_object is second
__result__ = (first, second)
)PY";
  scripts[2].source = R"PY(
import bpy
for _ in range(32):
    bpy.ops.mesh.primitive_cube_add()
last = bpy.context.active_object
try:
    bpy.ops.mesh.primitive_cube_add()
except RuntimeError:
    pass
else:
    raise AssertionError('Primitive exceeded the ID limit')
assert bpy.context.active_object is last
__result__ = last
)PY";
  PyObject *batch =
      BPY_task_scripts_run(scripts, {nullptr, Clock::now() + 15s});
  bool valid = batch && PyDict_SetItemString(globals, "batch", batch) == 0 &&
               execute(globals, R"PY(
assert bpy.context.active_object is before_active
assert set(bpy.context.selected_objects) == set(before_selected)
failed, repeated, limited = batch['tasks']
assert isinstance(failed['error'], ValueError)
assert str(failed['error']) == 'after-primitive'
assert len(failed['created_ids']) == 2
for row, count in ((repeated, 4), (limited, 64)):
    if row['error'] is not None:
        raise row['error']
    assert row['publication_error'] is None
    assert len(row['created_ids']) == count
assert tuple(obj.location.z for obj in repeated['result']) == (1, 2)
assert limited['result'] is limited['created_ids'][-1]
)PY");
  Py_XDECREF(batch);
  return valid;
}
} // namespace
PyObject *bpy_mixar_task_operator_probe(PyObject *, PyObject *scene) {
  if (!BLI_thread_is_main() || !G.background) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Operator diagnostic requires background Main");
    return nullptr;
  }
  BPYTaskScript prototype;
  prototype.scene = scene;
  prototype.epoch = BKE_mixar_task_access_registry().snapshot().epoch;
  try {
    return run(prototype);
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
}
bool BPY_task_operator_probe(const BPYTaskScript &prototype) {
  PyObject *globals = PyDict_New();
  if (!globals) {
    return false;
  }
  bool valid = execute(globals, R"PY(
import bpy
before_active = bpy.context.active_object
before_selected = list(bpy.context.selected_objects)
references = []
)PY");
  PyObject *batch = valid ? run(prototype) : nullptr;
  valid = batch && PyDict_SetItemString(globals, "batch", batch) == 0 &&
          execute(globals, verify);
  Py_XDECREF(batch);
  PyObject *error = PyErr_GetRaisedException();
  bool cleaned = execute(globals, cleanup);
  if (error) {
    PyErr_SetRaisedException(error);
  }
  if (valid && cleaned) {
    PyDict_DelItemString(globals, "batch");
    valid = execute(globals, "references = []\n") && faults(globals, prototype);
    error = PyErr_GetRaisedException();
    cleaned = execute(globals, cleanup);
    if (error) {
      PyErr_SetRaisedException(error);
    }
  }
  Py_DECREF(globals);
  return valid && cleaned;
}
