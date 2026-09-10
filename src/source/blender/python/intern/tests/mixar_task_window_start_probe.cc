/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../../BPY_parallel_diagnostic.hh"
#include "../bpy_capi_utils.hh"
#include "../bpy_rna.hh"
#include "../bpy_task_window_loop.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "DNA_ID.h"
#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include <stdexcept>
#include <thread>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
struct Proof {
  int started = 0, destroyed = 0, completed = 0;
  int readiness_checks = 0;
  bool valid = true;
};
bool denied(bool result) {
  const bool valid = !result && PyErr_ExceptionMatches(PyExc_RuntimeError);
  PyErr_Clear();
  return valid;
}
struct Request : BPYTaskWindowRequest {
  unsigned mesh_uid;
  int mode;
  std::shared_ptr<Proof> proof;
  Request(unsigned uid, int mode, std::shared_ptr<Proof> proof)
      : mesh_uid(uid), mode(mode), proof(std::move(proof)) {}
  ~Request() override { ++proof->destroyed; }
  bool ready() override { return mode != 0 || proof->readiness_checks++ != 0; }
  bool start(bContext *C) override {
    ++proof->started;
    proof->valid &= BLI_thread_is_main() && !BPY_task_main_legacy_active();
    // The start itself cannot be recursively stepped or schedule a successor.
    const auto nested = BPY_task_window_loop_step(C, [] {});
    proof->valid &= nested.handled && nested.failed && !nested.completed;
    std::unique_ptr<BPYTaskWindowRequest> duplicate =
        std::make_unique<Request>(mesh_uid, mode, std::make_shared<Proof>());
    proof->valid &=
        denied(BPY_task_window_loop_schedule(duplicate)) && bool(duplicate);
    if (mode == 1) {
      throw std::runtime_error("start fault");
    }
    if (mode == 2 || mode == 3) {
      return mode == 3;
    }
    auto owner = BPYTaskLifecycle::open();
    ID *id = owner ? BKE_libblock_find_session_uid(G_MAIN, mesh_uid) : nullptr;
    if (!id) {
      return false;
    }
    PointerRNA ptr = RNA_id_pointer_create(id);
    PyObject *mesh = pyrna_struct_CreatePyObject(&ptr);
    PyObject *vertices =
        mesh ? PyObject_GetAttrString(mesh, "vertices") : nullptr;
    PyObject *bindings =
        vertices ? Py_BuildValue("{s:O}", "mesh", mesh) : nullptr;
    std::vector<BPYTaskScript> scripts(10);
    for (int i = 0; i < 10; ++i) {
      auto &script = scripts[i];
      script.mesh = mesh;
      script.collection = vertices;
      script.bindings = bindings;
      script.handle = BKE_mixar_task_publish(*id);
      script.epoch = BKE_mixar_task_access_registry().snapshot().epoch;
      script.filename = "<queued-window-" + std::to_string(i) + ">";
      script.source = R"PY(
for index in range(10000):
    value = index * index
for attempt in range(100):
    try:
        mesh.vertices[0].co = (0,0,0)
        break
    except BlockingIOError:
        pass
else:
    raise AssertionError('Queued mesh stayed conflicted')
__result__ = len(mesh.vertices)
)PY";
    }
    bool valid =
        bindings && owner->start(scripts, {nullptr, Clock::now() + 5s});
    Py_XDECREF(bindings);
    Py_XDECREF(vertices);
    Py_XDECREF(mesh);
    auto state = proof;
    if (valid) {
      valid = BPY_task_window_loop_submit(
          owner,
          [state, fail = mode == 4](PyObject *batch, PyObject *error) {
            ++state->completed;
            state->valid &= batch && (fail ? bool(error) : !error);
            auto *rows = batch ? PyDict_GetItemString(batch, "tasks") : nullptr;
            state->valid &= rows && PyList_GET_SIZE(rows) == 10;
            for (Py_ssize_t i = 0; !fail && rows && i < PyList_GET_SIZE(rows);
                 ++i) {
              auto *row = PyList_GET_ITEM(rows, i);
              state->valid &=
                  PyDict_GetItemString(row, "error") == Py_None &&
                  PyLong_AsLong(PyDict_GetItemString(row, "result")) == 3;
            }
            return true;
          },
          state);
    }
    return valid && mode != 4;
  }
};
struct Drain {
  bContext *C;
  ~Drain() { BPY_task_window_loop_shutdown(C); }
};
bool run(unsigned uid, int mode) {
  auto *C = BPY_context_get();
  Drain drain{C};
  auto proof = std::make_shared<Proof>();
  std::unique_ptr<BPYTaskWindowRequest> request =
      std::make_unique<Request>(uid, mode, proof);
  if (mode == 7) {
    bool rejected = false;
    std::thread foreign([&] {
      auto gil = PyGILState_Ensure();
      rejected = denied(BPY_task_window_loop_schedule(request));
      PyGILState_Release(gil);
    });
    Py_BEGIN_ALLOW_THREADS foreign.join();
    Py_END_ALLOW_THREADS return rejected && request && proof->started == 0 &&
        !BPY_task_window_loop_owned();
  }
  bool valid;
  {
    BPYTaskLegacyScope legacy;
    valid = legacy.enter() && BPY_task_window_loop_schedule(request);
    valid &= !request && proof->started == 0 && BPY_task_window_loop_owned();
    auto early = BPY_task_window_loop_step(C, [&] { valid = false; });
    valid &= early.handled && early.failed && !early.completed &&
             proof->started == 0;
    BPYTaskHostScope host;
    valid &= denied(host.enter());
  }
  {
    BPYTaskHostScope host;
    valid &= denied(host.enter()); // Pending ownership survives the caller.
  }
  if (mode == 6) {
    BPY_task_window_loop_shutdown(C);
    return valid && proof->started == 0 && proof->destroyed == 1 &&
           !BPY_task_window_loop_owned();
  }
  if (mode == 5) {
    MixarTaskSceneReplacementScope replacement;
  }
  if (mode == 0) {
    int frames = 0;
    auto waiting = BPY_task_window_loop_step(C, [&] {
      ++frames;
      auto nested = BPY_task_window_loop_step(C, [] {});
      valid &= nested.handled && nested.failed && !nested.frame_ran;
      BPYTaskHostScope host;
      valid &= denied(host.enter());
    });
    valid &= waiting.handled && waiting.frame_ran && !waiting.completed &&
             !waiting.failed && frames == 1 && proof->started == 0;
  }
  auto first = BPY_task_window_loop_step(C, [&] { valid = false; });
  valid &= first.handled && !first.frame_ran && proof->destroyed == 1;
  const bool preflight_failure =
      mode == 1 || mode == 2 || mode == 3 || mode == 5;
  valid &= first.completed == preflight_failure && first.failed == (mode != 0);
  valid &= proof->started == (mode == 5 ? 0 : 1);
  auto final = std::move(first);
  const auto deadline = Clock::now() + 10s;
  while (!final.completed && Clock::now() < deadline) {
    final = BPY_task_window_loop_step(C, [] {});
    Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
    Py_END_ALLOW_THREADS
  }
  valid &= final.completed && final.failed == (mode != 0) && proof->valid &&
           proof->completed == (preflight_failure ? 0 : 1) &&
           !BPY_task_window_loop_owned() && !BPY_task_host_active();
  if (!valid && !PyErr_Occurred()) {
    PyErr_Format(PyExc_AssertionError,
                 "Window start mode=%d started=%d completed=%d destroyed=%d",
                 mode, proof->started, proof->completed, proof->destroyed);
  }
  return valid;
}
} // namespace

PyObject *bpy_mixar_task_window_start_probe(PyObject *, PyObject *) {
  if (!BLI_thread_is_main() || !G.background ||
      !BPY_parallel_diagnostic_active() || BPY_parallel_source_active()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Window start proof requires isolated fixed Main");
    return nullptr;
  }
  PyObject *globals = PyDict_New();
  const char *setup = R"PY(
import bpy
mesh = bpy.data.meshes.new('__QueuedStartMesh')
mesh.from_pydata([(0,0,0), (1,0,0), (0,1,0)], [], [(0,1,2)])
obj = bpy.data.objects.new('__QueuedStartObject', mesh)
bpy.context.scene.collection.objects.link(obj)
)PY";
  PyObject *setup_result =
      globals ? PyRun_String(setup, Py_file_input, globals, globals) : nullptr;
  bool valid = setup_result;
  Py_XDECREF(setup_result);
  auto *mesh = valid ? PyDict_GetItemString(globals, "mesh") : nullptr;
  auto *ptr = mesh ? pyrna_struct_as_ptr(mesh, &RNA_Mesh) : nullptr;
  unsigned uid = ptr ? ptr->owner_id->session_uid : 0;
  for (int mode = 0; valid && mode < 8; ++mode) {
    valid = run(uid, mode);
  }
  PyObject *saved = PyErr_GetRaisedException();
  if (mesh) {
    auto *cleanup =
        PyRun_String("bpy.data.objects.remove(obj, do_unlink=True); "
                     "bpy.data.meshes.remove(mesh)",
                     Py_file_input, globals, globals);
    Py_XDECREF(cleanup);
  }
  Py_XDECREF(globals);
  PyErr_Clear();
  PyErr_SetRaisedException(saved);
  return valid ? PyLong_FromLong(8) : nullptr;
}
