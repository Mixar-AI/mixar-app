/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../../BPY_parallel_diagnostic.hh"
#include "../bpy_capi_utils.hh"
#include "../bpy_rna.hh"
#include "../bpy_task_admission.hh"
#include "../bpy_task_script.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_undo_system.hh"
#include "BLI_threads.h"
#include "DNA_windowmanager_types.h"
#include "ED_undo.hh"
#include "RNA_prototypes.hh"
#include "WM_types.hh"

namespace {
bool require(bool valid, const char *message) {
  if (!valid && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError, message);
  }
  return valid;
}
bool execute(PyObject *globals, const char *source) {
  PyObject *result = PyRun_String(source, Py_file_input, globals, globals);
  const bool passed = result != nullptr;
  Py_XDECREF(result);
  return passed;
}
constexpr const char *setup = R"PY(
import bpy
names_before = {obj.name for obj in bpy.data.objects}
mesh_names_before = {mesh.name for mesh in bpy.data.meshes}
original_selection = [obj.name for obj in bpy.context.selected_objects]
original_active = bpy.context.active_object.name if bpy.context.active_object else None
mesh = bpy.data.meshes.new('__ParallelUndoMesh')
mesh.from_pydata([(0,0,0), (1,0,0), (0,1,0)], [], [(0,1,2)])
base = bpy.data.objects.new('__ParallelUndoBase', mesh)
alias = bpy.data.objects.new('__ParallelUndoAlias', mesh)
bpy.context.scene.collection.objects.link(base)
bpy.context.scene.collection.objects.link(alias)
base_name, alias_name, mesh_name = base.name, alias.name, mesh.name
scene = bpy.context.scene
vertices = mesh.vertices
sentinel = []
)PY";
constexpr const char *worker = R"PY(
import bpy
sentinel.append(index)
if index == 0:
    mesh.vertices.add(1)
    mesh.vertices[3].co = (2,3,4)
for _ in range(20):
    while True:
        try:
            mesh.vertices[0].co.x += 0.125
            break
        except BlockingIOError:
            pass
while True:
    try:
        base.location.z += 0.25
        break
    except BlockingIOError:
        pass
bpy.ops.mesh.primitive_cube_add(location=(index*3, 4, 0))
obj = bpy.context.active_object
obj.data.vertices[0].co.z = index
if fail and index == 9:
    raise ValueError('undo-partial-failure')
__result__ = (obj, mesh.vertices[0].co)
)PY";
constexpr const char *verify_after = R"PY(
base = bpy.data.objects[base_name]
mesh = base.data
assert bpy.data.objects[alias_name].data is mesh
assert tuple(mesh.vertices[0].co) == (25,0,0)
assert tuple(mesh.vertices[1].co) == (1,0,0)
assert tuple(base.location) == (0,0,2.5)
assert len(mesh.polygons) == 1
assert len(mesh.vertices) == 4 and tuple(mesh.vertices[3].co) == (2,3,4)
assert {obj.name for obj in bpy.data.objects} == names_before | {base_name, alias_name} | created_names
for name, (index, data_name) in created.items():
    obj = bpy.data.objects[name]
    assert obj.data.name == data_name and len(obj.data.vertices) == 8
    assert obj.data.vertices[0].co.z == index
    assert tuple(obj.location) == (index*3,4,0)
assert {obj.name for obj in bpy.context.selected_objects} == set(original_selection)
assert (bpy.context.active_object.name if bpy.context.active_object else None) == original_active
)PY";
constexpr const char *verify_before = R"PY(
base = bpy.data.objects[base_name]
mesh = base.data
assert bpy.data.objects[alias_name].data is mesh
assert tuple(mesh.vertices[0].co) == (0,0,0)
assert tuple(base.location) == (0,0,0)
assert len(mesh.vertices) == 3 and len(mesh.polygons) == 1
assert {obj.name for obj in bpy.data.objects} == names_before | {base_name, alias_name}
assert {mesh.name for mesh in bpy.data.meshes} == mesh_names_before | {mesh_name}
assert not escaped.is_valid
try:
    escaped.x
except ReferenceError:
    pass
else:
    raise AssertionError('Undo revived an expired worker vector')
)PY";

bool round(PyObject *globals, bool fail) {
  if (!execute(globals, setup)) {
    return false;
  }
  PyObject *mesh = PyDict_GetItemString(globals, "mesh");
  const PointerRNA *ptr = pyrna_struct_as_ptr(mesh, &RNA_Mesh);
  if (!ptr) {
    return false;
  }
  const auto handle = BKE_mixar_task_publish(*ptr->owner_id);
  const auto epoch = BKE_mixar_task_access_registry().snapshot().epoch;
  std::vector<BPYTaskScript> scripts(10);
  std::vector<PyObject *> bindings;
  for (int i = 0; i < 10; ++i) {
    auto &script = scripts[i];
    script.bindings = PyDict_Copy(globals);
    PyObject *index = PyLong_FromLong(i);
    const bool ready =
        script.bindings && index &&
        PyDict_SetItemString(script.bindings, "index", index) == 0 &&
        PyDict_SetItemString(script.bindings, "fail",
                             fail ? Py_True : Py_False) == 0;
    Py_XDECREF(index);
    bindings.push_back(script.bindings);
    if (!ready) {
      for (auto *value : bindings) {
        Py_XDECREF(value);
      }
      return false;
    }
    script.source = worker;
    script.filename = "<mixar-undo-" + std::to_string(i) + ">";
    script.mesh = mesh;
    script.collection = PyDict_GetItemString(globals, "vertices");
    script.handle = handle;
    script.epoch = epoch;
    script.scene = PyDict_GetItemString(globals, "scene");
    script.active_object = PyDict_GetItemString(globals, "base");
    script.allow_creation = true;
  }
  BPYTaskScriptPolicy policy{nullptr, std::chrono::steady_clock::now() +
                                          std::chrono::seconds(15)};
  policy.record_undo = true;
  // Disabled undo fails before the first source body, leaving no checkpoint.
  const int steps = U.undosteps;
  U.undosteps = 0;
  PyObject *batch = BPY_task_scripts_run(scripts, policy);
  bool valid = !batch && PyErr_ExceptionMatches(PyExc_RuntimeError) &&
               PyList_GET_SIZE(PyDict_GetItemString(globals, "sentinel")) == 0;
  Py_XDECREF(batch);
  PyErr_Clear();
  U.undosteps = steps;
  valid =
      require(valid, "Disabled undo did not reject before source execution");
  if (valid) {
    batch = BPY_task_scripts_run(scripts, policy);
    valid = batch && PyDict_SetItemString(globals, "batch", batch) == 0 &&
            PyDict_SetItemString(globals, "expected_failure",
                                 fail ? Py_True : Py_False) == 0;
    Py_XDECREF(batch);
  }
  for (auto *value : bindings) {
    Py_DECREF(value);
  }
  scripts.clear(); // No borrowed scene/root is reused across undo.
  if (!valid) {
    return false;
  }
  valid = execute(globals, R"PY(
assert batch['undo_recorded'] and batch['undo_error'] is None, batch['undo_error']
assert len(sentinel) == 10
assert sum(row['error'] is not None for row in batch['tasks']) == int(expected_failure)
created = {}
for index, row in enumerate(batch['tasks']):
    error = row['error']
    if error is not None:
        assert index == 9 and isinstance(error, ValueError) and str(error) == 'undo-partial-failure', error
    obj = next(value for value in row['created_ids'] if isinstance(value, bpy.types.Object))
    created[obj.name] = (index, obj.data.name)
created_names = set(created)
escaped = batch['tasks'][0]['result'][1]
assert not escaped.is_valid
)PY") && execute(globals, verify_after);
  auto *context = BPY_context_get();
  auto *stack = CTX_wm_manager(context)->runtime->undo_stack;
  auto *after = stack->step_active;
  auto *before = after->prev;
  for (int cycle = 0; valid && cycle < 2; ++cycle) {
    ED_undo_pop(context);
    valid = require(stack->step_active == before,
                    "Undo did not reach the batch baseline") &&
            execute(globals, verify_before);
    // Native handles published before the undo must not resolve old pointers.
    valid = valid &&
            require(!BKE_mixar_task_access_registry().contains_handle(handle),
                    "Undo left a pre-undo native Mesh handle registered");
    if (valid) {
      ED_undo_redo(context);
      valid = require(stack->step_active == after,
                      "Redo did not reach the final batch checkpoint") &&
              execute(globals, verify_after);
    }
  }
  if (valid) {
    valid = execute(globals, R"PY(
for obj in list(bpy.data.objects):
    if obj.name not in names_before:
        bpy.data.objects.remove(obj, do_unlink=True)
for mesh in list(bpy.data.meshes):
    if mesh.name not in mesh_names_before:
        bpy.data.meshes.remove(mesh)
)PY");
  }
  return valid;
}
} // namespace

PyObject *bpy_mixar_task_undo_probe(PyObject *, PyObject *) {
  if (!BLI_thread_is_main() || !G.background ||
      !BPY_parallel_diagnostic_active() || BPY_parallel_source_active()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Undo proof requires isolated fixed diagnostic Main");
    return nullptr;
  }
  BPYTaskHostScope host;
  if (!host.enter()) {
    return nullptr;
  }
  PyObject *globals = PyDict_New();
  if (!globals) {
    return nullptr;
  }
  bool valid = false;
  try {
    valid = round(globals, false) && round(globals, true);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  Py_DECREF(globals);
  if (!valid) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_AssertionError,
                      "Parallel batch undo/redo proof failed");
    }
    return nullptr;
  }
  Py_RETURN_TRUE;
}
