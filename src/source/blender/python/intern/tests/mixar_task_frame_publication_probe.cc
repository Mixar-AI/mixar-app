/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../../BPY_parallel_diagnostic.hh"
#include "../bpy_capi_utils.hh"
#include "../bpy_rna.hh"
#include "../bpy_task_window_loop.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_mixar_task_changes.hh"
#include "BLI_threads.h"
#include "RNA_prototypes.hh"
#include <atomic>
#include <thread>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
bool execute(PyObject *globals, const char *code) {
  auto *result = PyRun_String(code, Py_file_input, globals, globals);
  const bool valid = result != nullptr;
  Py_XDECREF(result);
  return valid;
}
struct Globals {
  PyObject *value = PyDict_New();
  ~Globals() {
    auto *saved = PyErr_GetRaisedException();
    if (value) {
      execute(value, R"PY(
if 'original_objects' in globals():
    for obj in list(bpy.data.objects):
        if obj.name not in original_objects:
            bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if mesh.name not in original_meshes:
            bpy.data.meshes.remove(mesh)
)PY");
    }
    Py_XDECREF(value);
    PyErr_Clear();
    PyErr_SetRaisedException(saved);
  }
};
struct Progress {
  std::atomic<int> phase = 1, marks = 0;
  const bool invalid_journal;
  explicit Progress(bool invalid) : invalid_journal(invalid) {}
};
Progress *progress(PyObject *self) {
  return static_cast<Progress *>(
      PyCapsule_GetPointer(self, "frame-publication"));
}
PyObject *phase(PyObject *self, PyObject *) {
  auto *state = progress(self);
  if (!state) {
    return nullptr;
  }
  Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
  Py_END_ALLOW_THREADS return PyLong_FromLong(state->phase);
}
PyObject *mark(PyObject *self, PyObject *) {
  auto *state = progress(self);
  if (!state) {
    return nullptr;
  }
  if (state->invalid_journal) {
    // Native metadata fault injection; no pointer is fabricated or
    // dereferenced.
    for (uint64_t i = 1; i <= 257; ++i) {
      blender::mixar::parallel::TaskChangeScope::record(
          {1000000 + i}, blender::mixar::parallel::GeometryChange);
    }
  }
  ++state->marks;
  Py_RETURN_NONE;
}
PyMethodDef phase_def = {"phase", phase, METH_NOARGS, nullptr};
PyMethodDef mark_def = {"mark", mark, METH_NOARGS, nullptr};
struct Drain {
  bContext *C;
  ~Drain() { BPY_task_window_loop_shutdown(C); }
};

bool run(int mode) {
  Globals globals;
  const bool shared = mode == 1, invalid = mode == 2, removed = mode >= 6;
  const int creation = mode < 3 ? 0 : 1 + (mode - 3) % 3;
  if (!globals.value ||
      PyDict_SetItemString(globals.value, "shared",
                           shared ? Py_True : Py_False) < 0 ||
      !execute(globals.value, R"PY(
import bpy
original_objects = {o.name for o in bpy.data.objects}
original_meshes = {m.name for m in bpy.data.meshes}
objects, meshes = [], []
for index in range(10):
    if shared and meshes:
        mesh = meshes[0]
    else:
        mesh = bpy.data.meshes.new('__FramePublicationMesh')
        mesh.from_pydata([(0,0,0), (1,0,0), (0,1,0)], [], [(0,1,2)])
    obj = bpy.data.objects.new('__FramePublicationObject', mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location.x = index * 3
    objects.append(obj)
    meshes.append(mesh)
scene = bpy.context.scene
base_objects = {o.name for o in bpy.data.objects}
bpy.context.view_layer.update()
)PY")) {
    return false;
  }
  auto owner = BPYTaskLifecycle::open();
  if (!owner) {
    return false;
  }
  auto state = std::make_shared<Progress>(invalid);
  auto *capsule = PyCapsule_New(state.get(), "frame-publication", nullptr);
  auto *phase_fn = capsule ? PyCFunction_New(&phase_def, capsule) : nullptr;
  auto *mark_fn = capsule ? PyCFunction_New(&mark_def, capsule) : nullptr;
  std::vector<BPYTaskScript> scripts(10);
  std::vector<PyObject *> bindings, collections;
  bool valid = phase_fn && mark_fn;
  for (int i = 0; valid && i < 10; ++i) {
    auto &script = scripts[i];
    auto *mesh =
        PyList_GET_ITEM(PyDict_GetItemString(globals.value, "meshes"), i);
    auto *obj =
        PyList_GET_ITEM(PyDict_GetItemString(globals.value, "objects"), i);
    script.bindings = Py_BuildValue("{s:O,s:O,s:O,s:O,s:i,s:i}", "mesh", mesh,
                                    "obj", obj, "phase", phase_fn, "mark",
                                    mark_fn, "creation", creation, "index", i);
    bindings.push_back(script.bindings);
    script.mesh = mesh;
    script.collection = PyObject_GetAttrString(mesh, "vertices");
    collections.push_back(script.collection);
    script.scene = PyDict_GetItemString(globals.value, "scene");
    script.active_object = obj;
    script.allow_creation = creation != 0;
    auto *ptr = pyrna_struct_as_ptr(mesh, &RNA_Mesh);
    valid = script.bindings && script.collection && ptr;
    if (!valid) {
      break;
    }
    script.handle = BKE_mixar_task_publish(*ptr->owner_id);
    script.epoch = BKE_mixar_task_access_registry().snapshot().epoch;
    script.filename = "<frame-publication-" + std::to_string(i) + ">";
    script.source = R"PY(
if creation:
    import bpy
    if creation == 3:
        bpy.ops.mesh.primitive_plane_add(size=1)
        obj = bpy.context.active_object
        mesh = obj.data
    else:
        mesh = bpy.data.meshes.new('__LiveCreatedMesh') if creation == 1 else mesh.copy()
        obj = bpy.data.objects.new('__LiveCreatedObject', mesh)
        bpy.context.scene.collection.objects.link(obj)
    if creation == 1:
        mesh.from_pydata([(0,0,0), (1,0,0), (0,1,0)], [], [(0,1,2)])
    mesh.vertices[0].co = (0,0,0)
    obj.location = (index*3,0,0)
for step in (1,2):
    while phase() < step:
        pass
    obj.location.z = step
    for attempt in range(100):
        try:
            mesh.vertices[0].co.x += 1
            break
        except BlockingIOError:
            pass
    else:
        raise AssertionError('Frame mesh edit stayed conflicted')
    mark()
    while phase() <= step:
        pass
)PY";
  }
  BPYTaskScriptPolicy policy{nullptr, Clock::now() + 15s};
  valid = valid && owner->start(scripts, policy);
  for (auto *value : bindings) {
    Py_XDECREF(value);
  }
  for (auto *value : collections) {
    Py_XDECREF(value);
  }
  Py_XDECREF(mark_fn);
  Py_XDECREF(phase_fn);
  Py_XDECREF(capsule);
  if (!valid) {
    return false;
  }
  auto *C = BPY_context_get();
  Drain drain{C};
  auto *borrowed = owner.get();
  int views = 0, completions = 0, publication_errors = 0;
  auto complete = [&](PyObject *result, PyObject *error) {
    ++completions;
    valid &=
        result &&
        ((invalid || removed)
             ? error && PyErr_GivenExceptionMatches(error, PyExc_RuntimeError)
             : !error);
    if (result) {
      auto *rows = PyDict_GetItemString(result, "tasks");
      valid &= rows && PyList_GET_SIZE(rows) == 10;
      for (Py_ssize_t i = 0; rows && i < PyList_GET_SIZE(rows); ++i) {
        auto *row = PyList_GET_ITEM(rows, i);
        auto *pub = PyDict_GetItemString(row, "publication_error");
        publication_errors += pub && pub != Py_None;
        if (!invalid && !removed) {
          auto *task_error = PyDict_GetItemString(row, "error");
          if (task_error && task_error != Py_None) {
            PyErr_DisplayException(task_error);
          }
          auto *affected = PyDict_GetItemString(row, "affected_ids");
          valid &= pub == Py_None && affected && PyTuple_Check(affected) &&
                   PyTuple_GET_SIZE(affected) == (creation ? 3 : 2) &&
                   PyDict_GetItemString(row, "error") == Py_None;
        }
      }
    }
    if (result && creation) {
      valid &= PyDict_SetItemString(globals.value, "batch", result) == 0;
      valid &= execute(globals.value, removed ? R"PY(
reported_removed = {uid for row in batch['tasks'] for uid in row['removed_created_ids']}
reported_live = {value.session_uid for row in batch['tasks'] for value in row['created_ids']}
assert reported_removed == set(removed_uids)
assert len(reported_live) == 18
assert not reported_live.intersection(replacement_uids)
assert tuple(replacement.location) == (99,0,99)
assert tuple(replacement.data.vertices[0].co) == (77,0,0)
)PY"
                                              : R"PY(
reported_live = {value.session_uid for row in batch['tasks'] for value in row['created_ids']}
expected_live = {uid for obj in objects for uid in (obj.session_uid, obj.data.session_uid)}
assert reported_live == expected_live and len(reported_live) == 20
assert not any(row['removed_created_ids'] for row in batch['tasks'])
)PY");
    }
    return true; // Preserve partial state on a publication failure.
  };
  if (!BPY_task_window_loop_submit(owner, complete, state)) {
    return false;
  }
  BPYTaskWindowStep result;
  const auto deadline = Clock::now() + 10s;
  while (!result.completed && Clock::now() < deadline) {
    result = BPY_task_window_loop_step(C, [&] {
      const int current = state->phase;
      if (invalid || current > 2 || state->marks != current * 10) {
        return;
      }
      valid &= !borrowed->snapshot().finished;
      auto *expected = PyLong_FromLong(current);
      if (!expected) {
        valid = false;
        return;
      }
      valid &=
          PyDict_SetItemString(globals.value, "expected_phase", expected) == 0;
      Py_DECREF(expected);
      if (creation) {
        valid &= execute(globals.value, R"PY(
objects = sorted((o for o in bpy.data.objects if o.name not in base_objects), key=lambda o: o.location.x)
assert len(objects) == 10
)PY");
      }
      valid &= execute(globals.value, R"PY(
bpy.context.view_layer.update()
graph = bpy.context.evaluated_depsgraph_get()
for index, obj in enumerate(objects):
    evaluated = obj.evaluated_get(graph)
    assert tuple(evaluated.matrix_world.translation) == (index*3,0,expected_phase)
    assert tuple(evaluated.data.vertices[0].co) == (expected_phase*(10 if shared else 1),0,0)
del evaluated, graph
)PY");
      ++views;
      if (removed) {
        valid &= execute(globals.value, R"PY(
victim = objects[0]
victim_mesh = victim.data
removed_uids = (victim.session_uid, victim_mesh.session_uid)
victim_names = (victim.name, victim_mesh.name)
bpy.data.objects.remove(victim, do_unlink=True)
bpy.data.meshes.remove(victim_mesh)
replacement_mesh = bpy.data.meshes.new(victim_names[1])
replacement_mesh.from_pydata([(77,0,0), (78,0,0), (77,1,0)], [], [(0,1,2)])
replacement = bpy.data.objects.new(victim_names[0], replacement_mesh)
bpy.context.scene.collection.objects.link(replacement)
replacement.location = (99,0,99)
replacement_uids = (replacement.session_uid, replacement_mesh.session_uid)
assert not set(removed_uids).intersection(replacement_uids)
del victim, victim_mesh
)PY");
        return; // Keep workers waiting; the next ledger validation must cancel
                // them.
      }
      state->phase = current + 1;
    });
    Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
    Py_END_ALLOW_THREADS
  }
  valid &= result.completed && completions == 1 &&
           result.failed == (invalid || removed) && !BPY_task_host_active() &&
           !BPY_task_window_loop_owned();
  valid &= (invalid || removed) ? publication_errors > 0
                                : views == 2 && state->marks == 20;
  if (removed) {
    valid &= views == 1 && state->marks == 10;
  }
  if (!valid && !PyErr_Occurred()) {
    PyErr_Format(
        PyExc_AssertionError,
        "Frame publication mode=%d completed=%d views=%d marks=%d errors=%d",
        mode, int(result.completed), views, state->marks.load(),
        publication_errors);
  }
  return valid;
}
} // namespace

PyObject *bpy_mixar_task_frame_publication_probe(PyObject *, PyObject *) {
  if (!BLI_thread_is_main() || !G.background ||
      !BPY_parallel_diagnostic_active() || BPY_parallel_source_active()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Frame publication proof requires isolated fixed Main");
    return nullptr;
  }
  for (int mode = 0; mode < 9; ++mode) {
    if (!run(mode)) {
      return nullptr;
    }
  }
  return PyLong_FromLong(9);
}
