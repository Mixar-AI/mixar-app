/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_batch_probe.hh"
#include "../bpy_task_admission.hh"
#include <atomic>
#include <condition_variable>
#include <mutex>
#include <thread>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
bool execute(PyObject *globals, const char *source) {
  PyObject *result = PyRun_String(source, Py_file_input, globals, globals);
  const bool passed = result != nullptr;
  Py_XDECREF(result);
  return passed;
}
bool rejected(const BPYTaskScript &script) {
  PyObject *result =
      BPY_task_scripts_run({script}, {nullptr, Clock::now() + 5s});
  const bool passed = !result && PyErr_ExceptionMatches(PyExc_RuntimeError);
  Py_XDECREF(result);
  PyErr_Clear();
  return passed;
}
bool occupied(const BPYTaskScript &script) {
  std::mutex mutex;
  std::condition_variable changed;
  bool ready = false, release = false;
  std::atomic<bool> entered = false;
  std::thread outsider([&] {
    const auto gil = PyGILState_Ensure();
    {
      BPYTaskLegacyScope legacy;
      entered = legacy.enter();
      PyErr_Clear();
      Py_BEGIN_ALLOW_THREADS {
        std::unique_lock lock(mutex);
        ready = true;
        changed.notify_all();
        changed.wait_for(lock, 5s, [&] { return release; });
      }
      Py_END_ALLOW_THREADS
    }
    PyGILState_Release(gil);
  });
  bool observed;
  Py_BEGIN_ALLOW_THREADS {
    std::unique_lock lock(mutex);
    observed = changed.wait_for(lock, 5s, [&] { return ready; });
  }
  Py_END_ALLOW_THREADS const bool passed =
      observed && entered && rejected(script);
  {
    std::lock_guard lock(mutex);
    release = true;
  }
  changed.notify_all();
  Py_BEGIN_ALLOW_THREADS outsider.join();
  Py_END_ALLOW_THREADS return passed && !BPY_task_batch_active();
}
bool real_legacy(const BPYTaskScript &script, PyObject *globals) {
  if (script.active_object == nullptr || script.active_object == Py_None) {
    return true;
  }
  bool valid = execute(globals, R"PY(
import threading
legacy_started, legacy_release = threading.Event(), threading.Event()
legacy_errors = []
original_location = tuple(obj.location)
class LegacyNumber:
    def __float__(self):
        legacy_started.set()
        assert legacy_release.wait(5)
        return original_location[0]
def legacy_setter():
    try:
        obj.location = (LegacyNumber(), original_location[1], original_location[2])
    except BaseException as error:
        legacy_errors.append(error)
legacy_thread = threading.Thread(target=legacy_setter)
legacy_thread.start()
assert legacy_started.wait(5)
)PY");
  valid = valid && rejected(script);
  PyObject *error = PyErr_GetRaisedException();
  const bool cleaned = execute(globals, R"PY(
legacy_release.set()
legacy_thread.join(timeout=6)
assert not legacy_thread.is_alive()
if legacy_errors:
    raise legacy_errors[0]
assert tuple(obj.location) == original_location
assert sentinel[0] == 0
)PY");
  if (error) {
    PyErr_SetRaisedException(error);
  }
  return valid && cleaned && !BPY_task_batch_active();
}
bool real_bmesh(const BPYTaskScript &script, PyObject *globals) {
  bool valid = execute(globals, R"PY(
import bmesh, threading
legacy_started, legacy_release = threading.Event(), threading.Event()
legacy_errors = []
legacy_bm = bmesh.new()
original_count = len(mesh.vertices)
class LegacyIndex:
    def __index__(self):
        legacy_started.set()
        assert legacy_release.wait(5)
        return 0
def legacy_import():
    try:
        legacy_bm.from_mesh(mesh, shape_key_index=LegacyIndex())
    except BaseException as error:
        legacy_errors.append(error)
legacy_thread = threading.Thread(target=legacy_import)
legacy_thread.start()
assert legacy_started.wait(5)
)PY");
  valid = valid && rejected(script);
  PyObject *error = PyErr_GetRaisedException();
  const bool cleaned = execute(globals, R"PY(
legacy_release.set()
legacy_thread.join(timeout=6)
assert not legacy_thread.is_alive()
try:
    if legacy_errors:
        raise legacy_errors[0]
    assert len(legacy_bm.verts) == original_count
    assert sentinel[0] == 0
finally:
    legacy_bm.free()
)PY");
  if (error) {
    PyErr_SetRaisedException(error);
  }
  return valid && cleaned && !BPY_task_batch_active();
}
constexpr const char *setup = R"PY(
import bpy, _bpy, threading, bmesh, gpu
from mathutils.bvhtree import BVHTree
from array import array
started, finished = threading.Event(), threading.Event()
errors, rejected_actions = [], []
original_name = mesh.name
points = mesh.vertices
buffer = array('f', [0]) * (len(points)*3)
get_points, pointer = points.foreach_get, mesh.as_pointer
iterator = iter(points)
bm = bmesh.new()
depsgraph = bpy.context.evaluated_depsgraph_get()
image = bpy.data.images.new('NativeIntervalProbe', width=1, height=1)
actions = [lambda: mesh.name, lambda: setattr(mesh, 'name', 'UnmanagedRename'),
           lambda: get_points('co', buffer), pointer, lambda: repr(mesh),
           lambda: hash(mesh), lambda: next(iterator, None),
           lambda: len(bpy.data.meshes),
           lambda: _bpy.ops.call('mesh.primitive_cube_add', {}),
           lambda: _bpy.ops.poll('mesh.primitive_cube_add'),
           lambda: bmesh.from_edit_mesh(mesh), lambda: bmesh.update_edit_mesh(mesh),
           lambda: bm.to_mesh(mesh), lambda: bm.from_mesh(mesh),
           lambda: gpu.texture.from_image(image), lambda: bm.to_mesh(None)]
if obj is not None:
    vector, matrix = obj.location, obj.matrix_world
    actions += [lambda: vector.x, lambda: setattr(vector, 'x', 99),
                lambda: matrix[0][0], lambda: vector.is_valid, lambda: matrix.is_valid,
                lambda: bm.from_object(obj, depsgraph),
                lambda: BVHTree.FromObject(obj, depsgraph)]
def unrelated():
    try:
        assert started.wait(5)
        for index, action in enumerate(actions):
            try:
                action()
            except RuntimeError:
                rejected_actions.append(index)
            else:
                raise AssertionError('Unrelated RNA action was admitted: '+str(index))
    except BaseException as error:
        errors.append(error)
    finally:
        finished.set()
thread = threading.Thread(target=unrelated)
thread.start()
)PY";
constexpr const char *worker = R"PY(
from mathutils import Matrix
started.set()
assert finished.wait(5)
mesh.transform(Matrix.Identity(4))
__result__ = 1
)PY";
constexpr const char *verify = R"PY(
thread.join(timeout=6)
assert not thread.is_alive()
bm.free()
bpy.data.images.remove(image)
if errors:
    raise errors[0]
assert rejected_actions == list(range(len(actions)))
assert mesh.name == original_name
if obj is not None:
    assert vector.is_valid and matrix.is_valid
assert sentinel[0] == 0
)PY";
bool host_checkpoint(PyObject *globals) {
  if (!execute(globals, setup)) {
    return false;
  }
  const bool signaled =
      execute(globals, "started.set()\nassert finished.wait(5)\n");
  PyObject *error = PyErr_GetRaisedException();
  const bool checked = execute(globals, verify);
  if (error) {
    PyErr_SetRaisedException(error);
  }
  return signaled && checked;
}
bool host_session(const BPYTaskScript &script, PyObject *globals) {
  bool valid;
  {
    BPYTaskHostScope host;
    if (!host.enter()) {
      return false;
    }
    BPYTaskHostScope nested;
    valid = !nested.enter() && PyErr_ExceptionMatches(PyExc_RuntimeError);
    PyErr_Clear();
    valid = valid && BPY_task_host_active() && !BPY_task_batch_active() &&
            host_checkpoint(globals);
    for (int i = 0; valid && i < 2; ++i) {
      PyObject *batch =
          BPY_task_scripts_run({script}, {nullptr, Clock::now() + 10s});
      if (batch) {
        PyObject *row =
            PyList_GET_ITEM(PyDict_GetItemString(batch, "tasks"), 0);
        valid = PyDict_GetItemString(row, "error") == Py_None &&
                PyLong_AsLong(PyDict_GetItemString(row, "result")) == 1;
      } else {
        valid = false;
      }
      Py_XDECREF(batch);
      valid = valid && BPY_task_host_active() && !BPY_task_batch_active() &&
              host_checkpoint(globals);
    }
    if (!valid) {
      return false;
    }
    // Propagate an actual Python exception across host RAII destruction.
    valid = !execute(globals, "raise ValueError('host-cleanup')\n");
  }
  valid = valid && PyErr_ExceptionMatches(PyExc_ValueError);
  PyErr_Clear();
  valid = valid && !BPY_task_host_active() && !BPY_task_batch_active();
  if (!valid) {
    return false;
  }
  return execute(globals, R"PY(
recovered = []
def after_host():
    recovered.append(mesh.name)
thread = threading.Thread(target=after_host)
thread.start()
thread.join(timeout=6)
assert not thread.is_alive()
assert recovered == [original_name]
)PY");
}
} // namespace
bool BPY_task_batch_probe(const BPYTaskScript &prototype) {
  PyObject *globals =
      Py_BuildValue("{s:O,s:O,s:[i]}", "mesh", prototype.mesh, "obj",
                    prototype.active_object ? prototype.active_object : Py_None,
                    "sentinel", 0);
  if (!globals) {
    return false;
  }
  auto script = prototype;
  script.bindings = globals;
  script.checkpoint = {};
  script.source = "sentinel[0] = 1\n";
  script.filename = "<mixar-batch-admission>";
  bool valid = occupied(script) && real_legacy(script, globals) &&
               real_bmesh(script, globals);
  if (valid) {
    BPYTaskBatchScope batch;
    valid = batch.enter() && rejected(script);
  }
  valid = valid && !BPY_task_batch_active() && execute(globals, setup);
  if (valid) {
    script.source = worker;
    PyObject *batch =
        BPY_task_scripts_run({script}, {nullptr, Clock::now() + 10s});
    if (batch) {
      PyObject *row = PyList_GET_ITEM(PyDict_GetItemString(batch, "tasks"), 0);
      PyObject *error = PyDict_GetItemString(row, "error");
      valid = error == Py_None &&
              PyLong_AsLong(PyDict_GetItemString(row, "result")) == 1;
      if (error != Py_None) {
        PyErr_SetRaisedException(Py_NewRef(error));
      }
    } else {
      valid = false;
    }
    Py_XDECREF(batch);
    PyObject *error = PyErr_GetRaisedException();
    const bool checked = execute(globals, verify);
    if (error) {
      PyErr_SetRaisedException(error);
    }
    valid = valid && checked && !BPY_task_batch_active();
  }
  valid = valid && host_session(script, globals);
  Py_DECREF(globals);
  return valid;
}
