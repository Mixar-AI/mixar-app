/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_changes_probe.hh"
#include "mixar_task_retirement_wait_probe.hh"
#include "../bpy_rna.hh"
#include "../bpy_task_changes.hh"
#include "BLI_mixar_task_changes.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_mixar_task_mesh.hh"
#include "DEG_depsgraph.hh"
#include "DNA_ID.h"
#include <chrono>

namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
bool execute(PyObject *globals, const char *source) {
  PyObject *result = PyRun_String(source, Py_file_input, globals, globals);
  bool valid = result != nullptr;
  Py_XDECREF(result);
  return valid;
}
constexpr const char *setup = R"PY(
import bpy
created_meshes, created_objects = [], []
for i in range(10):
    mesh = bpy.data.meshes.new('__mixar_changes_mesh')
    created_meshes.append(mesh)
    if i != 8:
        mesh.from_pydata([(0,0,0), (1,0,0), (0,1,0)], [], [(0,1,2)])
    obj = bpy.data.objects.new('__mixar_changes_object', mesh)
    created_objects.append(obj)
    bpy.context.scene.collection.objects.link(obj)
    modifier = obj.modifiers.new('PublicationProof', 'ARRAY')
    modifier.count = 2
    modifier.use_relative_offset = False
    modifier.use_constant_offset = True
    modifier.constant_offset_displace = (10, 0, 0)
bpy.context.view_layer.update()
dg = bpy.context.evaluated_depsgraph_get()
# Populate evaluated caches BEFORE worker writes, without reading raw storage later.
evaluated_before = [obj.evaluated_get(dg) for obj in created_objects]
assert [len(obj.data.vertices) for obj in evaluated_before] == [6]*8 + [0,6]
assert all(obj.data.vertices[0].co.x == 0 for obj in evaluated_before if len(obj.data.vertices))
)PY";
constexpr const char *program = R"PY(
from mathutils import Matrix
from array import array
if index == 0:
    assert len(mesh.vertices) == 3
    try:
        mesh.materials
    except RuntimeError:
        pass
    else:
        raise AssertionError('Material bindings accepted without admission')
elif index == 1:
    try:
        mesh.transform(Matrix.Identity(3))
    except ValueError:
        pass
    else:
        raise AssertionError('Invalid matrix accepted')
elif index == 2:
    mesh.transform(Matrix.Translation((0.25, 0, 0)))
    raise ValueError('after-native-write')
elif index == 3:
    mesh.vertices.foreach_set('co', array('f', [2,0,0, 3,0,0, 2,1,0]))
elif index == 7:
    mesh.vertices.add(1)
elif index == 8:
    mesh.from_pydata([(4,0,0), (5,0,0), (4,1,0)], [], [(0,1,2)])
else:
    mesh.transform(Matrix.Translation((index*0.125, 0, 0)))
    mesh.transform(Matrix.Identity(4))
    if index == 9:
        obj.location.x = 3
__result__ = 1
)PY";
constexpr const char *verify = R"PY(
expected = [0, 0, 0.25, 2, 0.5, 0.625, 0.75, 0, 4, 1.125]
for i, row in enumerate(batch['tasks']):
    assert row['publication_error'] is None
    if i == 2:
        assert isinstance(row['error'], ValueError)
        assert str(row['error']) == 'after-native-write'
    else:
        if row['error'] is not None:
            raise row['error']
    changes = row['affected_ids']
    if i < 2:
        assert changes == ()
    else:
        assert len(changes) == (2 if i == 9 else 1)
        mesh_change = next(item for item in changes if item['id'] is created_meshes[i])
        assert mesh_change == {'id': created_meshes[i], 'geometry': True, 'transform': False, 'relations': False, 'shading': False}
        if i == 9:
            obj_change = next(item for item in changes if item['id'] is created_objects[i])
            assert obj_change == {'id': created_objects[i], 'geometry': False, 'transform': True, 'relations': False, 'shading': False}
# No manual ID/depsgraph tags between batch completion and this evaluation.
bpy.context.view_layer.update()
for i, obj in enumerate(created_objects):
    evaluated = obj.evaluated_get(dg)
    assert len(evaluated.data.vertices) == (8 if i == 7 else 6)
    assert evaluated.data.vertices[0].co.x == expected[i], (i, evaluated.data.vertices[0].co.x)
assert created_objects[9].evaluated_get(dg).matrix_world.translation.x == 3
)PY";

bool unpublished_control(PyObject *globals, uint64_t epoch) {
  auto *mesh = reinterpret_cast<BPy_StructRNA *>(
      PyList_GET_ITEM(PyDict_GetItemString(globals, "created_meshes"), 0));
  ID *id = mesh->ptr->owner_id;
  auto handle = BKE_mixar_task_publish(*id);
  // Translation has no public task Python method; exercise its refusal here.
  {
    using namespace blender::mixar::parallel;
    TaskChangeJournal full;
    TaskChangeScope scope(full);
    for (uint64_t i = 0; i < 256; ++i) {
      full.record({std::numeric_limits<uint64_t>::max() - i}, GeometryChange);
    }
    const auto refused = BKE_mixar_task_mesh_translate(handle, epoch, {99, 0, 0});
    if (refused.journal_admitted || !refused.valid_mesh || full.snapshot().overflow ||
        !execute(globals, "assert created_meshes[0].vertices[0].co.x == 0")) {
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_AssertionError, "Full journal admitted native translation");
      }
      return false;
    }
  }
  const auto changed = BKE_mixar_task_mesh_translate(handle, epoch, {2, 0, 0});
  if (!changed.valid_mesh) {
    PyErr_SetString(PyExc_AssertionError, "Control native write failed");
    return false;
  }
  const bool stale = execute(globals, R"PY(
bpy.context.view_layer.update()
assert created_meshes[0].vertices[0].co.x == 2
assert created_objects[0].evaluated_get(dg).data.vertices[0].co.x == 0
)PY");
  PyObject *error = PyErr_GetRaisedException();
  const auto restored =
      BKE_mixar_task_mesh_translate(handle, epoch, {-2, 0, 0});
  // Restore the CONTROL before the tested batch; the batch caller never tags.
  DEG_id_tag_update(id, ID_RECALC_GEOMETRY);
  const bool reset = restored.valid_mesh && execute(globals, R"PY(
bpy.context.view_layer.update()
assert created_objects[0].evaluated_get(dg).data.vertices[0].co.x == 0
)PY");
  if (error) {
    PyErr_SetRaisedException(error);
  }
  return stale && reset;
}

bool run(PyObject *globals, const BPYTaskScript &prototype) {
  std::vector<BPYTaskScript> scripts(10, prototype);
  PyObject *meshes = PyDict_GetItemString(globals, "created_meshes");
  PyObject *objects = PyDict_GetItemString(globals, "created_objects");
  std::vector<PyObject *> bindings, collections;
  bindings.reserve(10);
  collections.reserve(10);
  bool valid = true;
  for (int i = 0; i < 10; ++i) {
    auto &script = scripts[i];
    script.mesh = PyList_GET_ITEM(meshes, i);
    script.active_object = PyList_GET_ITEM(objects, i);
    script.collection = PyObject_GetAttrString(script.mesh, "vertices");
    collections.push_back(script.collection);
    script.bindings = Py_BuildValue("{s:O,s:O,s:i}", "mesh", script.mesh, "obj",
                                    script.active_object, "index", i);
    bindings.push_back(script.bindings);
    if (!script.collection || !script.bindings) {
      valid = false;
      break;
    }
    auto *rna = reinterpret_cast<BPy_StructRNA *>(script.mesh);
    script.handle = BKE_mixar_task_publish(*rna->ptr->owner_id);
    script.checkpoint = {};
    script.selection = nullptr;
    script.allow_creation = false;
    script.additional_roots.clear();
    if (i == 6) {
      script.additional_roots = {
          {script.mesh, script.collection, nullptr, script.handle}};
    }
    script.source = program;
    script.filename = "<mixar-change-" + std::to_string(i) + ">";
  }
  PyObject *batch =
      valid ? BPY_task_scripts_run(scripts, {nullptr, Clock::now() + 10s})
            : nullptr;
  valid = batch && PyDict_SetItemString(globals, "batch", batch) == 0 &&
          execute(globals, verify);
  Py_XDECREF(batch);
  if (valid) {
    std::atomic<bool> cancelled = true;
    batch = BPY_task_scripts_run(scripts, {&cancelled, Clock::now() + 5s});
    valid = batch && PyDict_SetItemString(globals, "batch", batch) == 0 &&
            execute(globals, R"PY(
assert all(isinstance(row['error'], InterruptedError) and row['affected_ids'] == ()
           and row['publication_error'] is None for row in batch['tasks'])
)PY");
    Py_XDECREF(batch);
  }
  for (auto *value : collections) {
    Py_XDECREF(value);
  }
  for (auto *value : bindings) {
    Py_XDECREF(value);
  }
  return valid;
}

// Trusted diagnostic binding only; not installed on the public bpy module.
// The nested journal remains alive through synchronous Main dispatch return.
PyObject *bounded_call(PyObject *, PyObject *args) {
  using namespace blender::mixar::parallel;
  PyObject *callable;
  int poisoned;
  if (!PyArg_ParseTuple(args, "Op", &callable, &poisoned)) { return nullptr; }
  TaskChangeJournal journal;
  for (uint64_t i = 0; i < (poisoned ? 257 : 256); ++i) {
    journal.record({std::numeric_limits<uint64_t>::max() - i}, GeometryChange);
  }
  const auto before = journal.snapshot();
  TaskChangeScope scope(journal);
  PyObject *result = PyObject_CallNoArgs(callable);
  const auto after = journal.snapshot();
  if (after.revision != before.revision || after.size != before.size ||
      after.overflow != before.overflow) {
    Py_XDECREF(result);
    PyErr_SetString(PyExc_AssertionError, "Refused write changed the saturated journal");
    return nullptr;
  }
  return result;
}
PyMethodDef bounded_method = {"bounded_call", bounded_call, METH_VARARGS, nullptr};

bool bounded_writes(PyObject *globals, const BPYTaskScript &prototype) {
  if (!execute(globals, R"PY(
created_materials = []
for i in range(10):
    mat = bpy.data.materials.new('__mixar_bounded_'+str(i))
    created_materials.append(mat)
    mat.use_fake_user = True
    mat.use_nodes = True
    mat.node_tree.nodes.new('ShaderNodeRGB').name = 'BoundedRGB'
    mat.node_tree.nodes.new('ShaderNodeValue').name = 'BoundedValue'
)PY")) { return false; }
  PyObject *method = PyCFunction_New(&bounded_method, nullptr);
  if (!method) { return false; }
  PyObject *meshes = PyDict_GetItemString(globals, "created_meshes");
  PyObject *objects = PyDict_GetItemString(globals, "created_objects");
  std::vector<BPYTaskScript> scripts(10, prototype);
  std::vector<PyObject *> owned;
  bool valid = true;
  for (int i = 0; i < 10; ++i) {
    auto &script = scripts[i];
    script.mesh = PyList_GET_ITEM(meshes, i);
    script.active_object = PyList_GET_ITEM(objects, i);
    script.collection = PyObject_GetAttrString(script.mesh, "vertices");
    owned.push_back(script.collection);
    script.bindings = Py_BuildValue("{s:O,s:O,s:i,s:O}", "mesh", script.mesh,
        "obj", script.active_object, "index", i, "bounded_call", method);
    owned.push_back(script.bindings);
    if (!script.collection || !script.bindings) { valid = false; break; }
    script.handle = BKE_mixar_task_publish(
        *reinterpret_cast<BPy_StructRNA *>(script.mesh)->ptr->owner_id);
    script.allow_creation = true;
    script.checkpoint = {};
    script.selection = nullptr;
    script.additional_roots.clear();
    script.filename = "<mixar-bounded-writes-" + std::to_string(i) + ">";
    script.source = R"PY(
import bpy
from mathutils import Matrix
from array import array
mat = bpy.data.materials.get('__mixar_bounded_'+str(index))
nodes = mat.node_tree.nodes
links = mat.node_tree.links
edge = links[0]
rgb = nodes['BoundedRGB'].outputs[0]
value = nodes['BoundedValue'].outputs[0]
count = len(mesh.vertices)
def snapshot():
    coordinates = array('f', [0]) * (3*count)
    mesh.vertices.foreach_get('co', coordinates)
    return (tuple(coordinates), tuple(obj.location), mat.diffuse_color,
            mat.roughness, mat.metallic, rgb.default_value, value.default_value,
            len(nodes), len(mesh.vertices), len(links))
before = snapshot()
writes = [
    lambda: mesh.transform(Matrix.Translation((99, 0, 0))),
    lambda: setattr(obj, 'location', (99, 0, 0)),
    lambda: mesh.vertices.add(1),
    lambda: setattr(mat, 'diffuse_color', (1, 0, 0, 1)),
    lambda: setattr(mat, 'roughness', 0.125),
    lambda: setattr(mat, 'metallic', 0.75),
    lambda: setattr(rgb, 'default_value', (1, 0, 0, 1)),
    lambda: setattr(value, 'default_value', 99),
    lambda: nodes.new('ShaderNodeValue'),
    lambda: links.remove(edge),
    lambda: links.clear(),
]
if count:
    writes.extend([
        lambda: mesh.vertices.foreach_set('co', array('f', [99]) * (3*count)),
        lambda: setattr(mesh.vertices[0], 'co', (99, 0, 0)),
        lambda: setattr(mesh.vertices[0].co, 'x', 99),
    ])
else:
    writes.append(lambda: mesh.from_pydata([(99, 0, 0)], [], []))
for poisoned in (False, True):
    assert bounded_call(snapshot, poisoned) == before
    for write in writes:
        try:
            bounded_call(write, poisoned)
        except RuntimeError as error:
            assert 'journal' in str(error), str(error)
        else:
            raise AssertionError('Untracked mutation accepted')
        assert snapshot() == before
assert snapshot() == before
__result__ = len(writes) * 2
)PY";
  }
  PyObject *batch = valid ? BPY_task_scripts_run(scripts, {nullptr, Clock::now() + 20s}) : nullptr;
  valid = batch && PyDict_SetItemString(globals, "bounded_batch", batch) == 0 &&
          execute(globals, R"PY(
for i, row in enumerate(bounded_batch['tasks']):
    if row['error'] is not None:
        raise row['error']
    assert row['result'] == (24 if i == 8 else 28)
    assert row['affected_ids'] == () and row['publication_error'] is None
)PY");
  Py_XDECREF(batch);
  valid = valid && BPY_task_retirement_wait_probe(scripts[0]);
  for (PyObject *value : owned) { Py_XDECREF(value); }
  Py_DECREF(method);
  return valid;
}
} // namespace
bool BPY_task_changes_probe(const BPYTaskScript &prototype) {
  PyObject *globals = PyDict_New();
  if (!globals) {
    return false;
  }
  bool valid = false;
  try {
    valid = execute(globals, setup) &&
            unpublished_control(globals, prototype.epoch) &&
            bounded_writes(globals, prototype) &&
            run(globals, prototype);
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  PyObject *error = PyErr_GetRaisedException();
  const bool cleaned = execute(globals, R"PY(
for obj in globals().get('created_objects', []):
    bpy.data.objects.remove(obj, do_unlink=True)
for mesh in globals().get('created_meshes', []):
    bpy.data.meshes.remove(mesh)
for mat in globals().get('created_materials', []):
    bpy.data.materials.remove(mat)
)PY");
  if (error) {
    PyErr_SetRaisedException(error);
  }
  Py_DECREF(globals);
  return valid && cleaned;
}
