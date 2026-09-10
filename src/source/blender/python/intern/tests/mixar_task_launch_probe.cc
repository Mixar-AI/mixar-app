/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../../BPY_parallel_diagnostic.hh"
#include "../bpy_rna.hh"
#include "../bpy_task_admission.hh"
#include "../bpy_task_script.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "RNA_prototypes.hh"
#include <system_error>
#include <thread>

namespace {
bool execute(PyObject *globals, const char *source) {
  PyObject *result = PyRun_String(source, Py_file_input, globals, globals);
  const bool passed = result != nullptr;
  Py_XDECREF(result);
  return passed;
}
void launch_checkpoint(size_t index, const std::atomic<int> &active,
                       void *data) {
  if (index == 1) {
    // The first worker uses a native Mesh leaf, so it can finish without Main
    // pumping requests. Guarantee one completed scene edit before faulting.
    const auto deadline =
        std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (active.load() >
           1) { // This attempted launch already reserved one slot.
      if (std::chrono::steady_clock::now() >= deadline) {
        throw std::runtime_error("Launch probe first worker did not finish");
      }
      std::this_thread::yield();
    }
  }
  if (index == *static_cast<size_t *>(data)) {
    throw std::system_error(
        std::make_error_code(std::errc::resource_unavailable_try_again),
        "injected thread creation failure");
  }
}
constexpr const char *setup = R"PY(
import bpy
mesh = bpy.data.meshes.new('__MixarLaunchRecoveryMesh')
obj = bpy.data.objects.new('__MixarLaunchRecovery', mesh)
bpy.context.scene.collection.objects.link(obj)
mesh.vertices.add(10)
vertices = mesh.vertices
scene = bpy.context.scene
)PY";
constexpr const char *source = R"PY(
mesh.vertices[index].co.z = index + 1
print('completed', index)
__result__ = index + 100
)PY";
constexpr const char *verify = R"PY(
assert isinstance(batch['launch_error'], RuntimeError)
assert 'injected thread creation failure' in str(batch['launch_error'])
assert batch['undo_recorded'] and batch['undo_error'] is None
assert batch['main_dispatch_executed'] == 0
assert len(batch['tasks']) == 10
for index, row in enumerate(batch['tasks']):
    assert row['launched'] == (index < fail_after)
    assert row['publication_error'] is None and not row['created_ids']
    actual = tuple(mesh.vertices[index].co)
    assert actual[:2] == (index, 0)
    if index >= fail_after:
        assert row['status'] == 'not_started' and row['native_thread_id'] is None
        assert not row['execution_started'] and row['python_execution_events'] == 0
        assert row['error'] is None and row['result'] is None and row['stdout'] == ''
        assert not row['affected_ids'] and actual[2] == 0
    elif row['status'] == 'success':
        assert row['execution_started'] and row['native_thread_id'] is not None
        assert row['result'] == index + 100 and row['error'] is None
        assert row['stdout'] == f'completed {index}\n'
        assert len(row['affected_ids']) == 1 and actual[2] == index + 1
    else:
        assert row['status'] == 'error' and isinstance(row['error'], InterruptedError)
        assert actual[2] in (0, index + 1)
if fail_after:
    assert batch['tasks'][0]['status'] == 'success'
    assert mesh.vertices[0].co.z == 1
)PY";

bool run(PyObject *globals, PyObject *callback, size_t fail_after) {
  if (!execute(globals,
               "for i in range(10):\n    mesh.vertices[i].co = (i, 0, 0)\n")) {
    return false;
  }
  PyObject *mesh = PyDict_GetItemString(globals, "mesh");
  const PointerRNA *ptr = pyrna_struct_as_ptr(mesh, &RNA_Mesh);
  if (!ptr) {
    return false;
  }
  const auto handle = BKE_mixar_task_publish(*ptr->owner_id);
  std::vector<BPYTaskScript> scripts(10);
  std::vector<PyObject *> bindings;
  for (int i = 0; i < 10; ++i) {
    auto &script = scripts[i];
    script.bindings = Py_BuildValue("{s:O,s:i}", "mesh", mesh, "index", i);
    if (!script.bindings) {
      for (auto *value : bindings) {
        Py_DECREF(value);
      }
      return false;
    }
    bindings.push_back(script.bindings);
    script.source = source;
    script.filename = "<mixar-launch-fault-" + std::to_string(i) + ">";
    script.mesh = mesh;
    script.collection = PyDict_GetItemString(globals, "vertices");
    script.handle = handle;
    script.epoch = BKE_mixar_task_access_registry().snapshot().epoch;
    script.scene = PyDict_GetItemString(globals, "scene");
    script.active_object = PyDict_GetItemString(globals, "obj");
  }
  BPYTaskScriptPolicy policy{nullptr, std::chrono::steady_clock::now() +
                                          std::chrono::seconds(15)};
  policy.record_undo = true;
  policy.launch_checkpoint = launch_checkpoint;
  policy.launch_checkpoint_data = &fail_after;
  PyObject *batch = BPY_task_scripts_run(scripts, policy);
  for (auto *value : bindings) {
    Py_DECREF(value);
  }
  if (!batch) {
    return false;
  }
  PyObject *count = PyLong_FromSize_t(fail_after);
  bool valid = count &&
               PyDict_SetItemString(globals, "fail_after", count) == 0 &&
               PyDict_SetItemString(globals, "batch", batch) == 0 &&
               execute(globals, verify);
  if (valid) {
    // Run the real controller persistence while this host still owns Main.
    PyObject *saved =
        PyObject_CallFunctionObjArgs(callback, batch, count, nullptr);
    valid = saved == Py_True;
    Py_XDECREF(saved);
  }
  Py_XDECREF(count);
  Py_DECREF(batch);
  return valid;
}
} // namespace

PyObject *bpy_mixar_task_launch_probe(PyObject *, PyObject *callback) {
  if (!BLI_thread_is_main() || !G.background ||
      !BPY_parallel_diagnostic_active() || BPY_parallel_source_active() ||
      !PyCallable_Check(callback)) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Launch proof requires isolated fixed diagnostic Main and callback");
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
    valid = execute(globals, setup);
    for (size_t count : {0, 1, 3}) {
      if (!valid) {
        break;
      }
      valid = run(globals, callback, count);
    }
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  }
  Py_DECREF(globals);
  if (!valid) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_AssertionError,
                      "Worker launch recovery proof failed");
    }
    return nullptr;
  }
  Py_RETURN_TRUE;
}
