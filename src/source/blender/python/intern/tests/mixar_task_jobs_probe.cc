/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../../BPY_parallel_diagnostic.hh"
#include "../bpy_capi_utils.hh"
#include "../bpy_rna.hh"
#include "../bpy_task_admission.hh"
#include "../bpy_task_script.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_admission.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_wm_runtime.hh"
#include "BLI_listbase.h"
#include "BLI_threads.h"
#include "DNA_mesh_types.h"
#include "RNA_prototypes.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "wm.hh"
#include "wm_event_types.hh"
#include <atomic>
#include <chrono>
#include <thread>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
bool denied() {
  BPYTaskHostScope host;
  bool valid = !host.enter() && PyErr_ExceptionMatches(PyExc_RuntimeError);
  PyErr_Clear();
  BPYTaskBatchScope batch;
  valid &= !batch.enter() && PyErr_ExceptionMatches(PyExc_RuntimeError);
  PyErr_Clear();
  return valid;
}
struct State {
  Mesh *mesh;
  std::atomic<bool> wrote[2] = {false, false};
  std::atomic<bool> release[2] = {false, false};
  std::atomic<bool> timeout = false;
  int init = 0, update = 0, end = 0, completed = 0, canceled = 0, freed = 0;
  bool valid = true;
  explicit State(Mesh *mesh) : mesh(mesh) {}
  void callback() {
    valid &= BLI_thread_is_main() &&
             BKE_mixar_task_admission().reserved_jobs() == 1 && denied();
  }
};
struct Run {
  State *state;
  int index;
};
void init(void *p) {
  auto &s = *static_cast<Run *>(p)->state;
  s.callback();
  ++s.init;
}
void update(void *p) {
  auto &s = *static_cast<Run *>(p)->state;
  s.callback();
  ++s.update;
}
void end(void *p) {
  auto &s = *static_cast<Run *>(p)->state;
  s.callback();
  ++s.end;
}
void completed(void *p) {
  auto &s = *static_cast<Run *>(p)->state;
  s.callback();
  ++s.completed;
}
void canceled(void *p) {
  auto &s = *static_cast<Run *>(p)->state;
  s.callback();
  ++s.canceled;
}
void free_run(void *p) {
  auto *run = static_cast<Run *>(p);
  run->state->callback();
  ++run->state->freed;
  delete run;
}
void worker(void *p, wmJobWorkerStatus *) {
  auto &run = *static_cast<Run *>(p);
  auto &s = *run.state;
  // The WM job reservation excludes script admission across this native write.
  s.mesh->vert_positions_for_write()[0].z += 1.0f;
  s.mesh->tag_positions_changed();
  s.wrote[run.index] = true;
  const auto deadline = Clock::now() + 5s;
  while (!s.release[run.index] && Clock::now() < deadline) {
    std::this_thread::sleep_for(1ms);
  }
  if (!s.release[run.index]) {
    s.timeout = true;
  }
}
wmJob *make_job(wmWindowManager *wm, State &s, int index = 0) {
  auto *job = WM_jobs_get(wm, nullptr, &s, "Mixar native admission probe",
                          eWM_JobFlag(0), WM_JOB_TYPE_RENDER_PREVIEW);
  WM_jobs_customdata_set(job, new Run{&s, index}, free_run);
  WM_jobs_callbacks_ex(job, worker, init, update, end, completed, canceled);
  WM_jobs_timer(job, 0.001, 0, 0);
  return job;
}
void tick(wmWindowManager *wm) {
  // This isolated probe begins with no jobs and owns the only TIMERJOBS timer.
  LISTBASE_FOREACH_MUTABLE(wmTimer *, timer, &wm->runtime->timers) {
    if (timer->event_type == TIMERJOBS) {
      wm_jobs_timer(wm, timer);
    }
  }
}
template <typename Predicate>
bool until(wmWindowManager *wm, Predicate predicate, bool service = true) {
  const auto deadline = Clock::now() + 6s;
  while (!predicate() && Clock::now() < deadline) {
    if (service) {
      tick(wm);
    }
    Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
    Py_END_ALLOW_THREADS
  }
  return predicate();
}
bool simple_case(wmWindowManager *wm, Mesh *mesh, int which) {
  State s(mesh);
  const float before = mesh->vert_positions()[0].z;
  auto *job = make_job(wm, s);
  bool valid = BKE_mixar_task_admission().reserved_jobs() == 1 && denied();
  valid &= WM_jobs_get(wm, nullptr, &s, "reuse", eWM_JobFlag(0),
                       WM_JOB_TYPE_RENDER_PREVIEW) == job &&
           BKE_mixar_task_admission().reserved_jobs() == 1;
  if (which == 3) {
    // Pending custom-data replacement and disposal also remain reserved.
    WM_jobs_customdata_set(job, new Run{&s, 1}, free_run);
    valid &= s.freed == 1 && s.init == 0 && denied();
    WM_jobs_kill_all_from_owner(wm, &s);
    return valid && s.valid && s.freed == 2 && s.init == 0 &&
           BKE_mixar_task_admission().reserved_jobs() == 0;
  }
  WM_jobs_start(wm, job);
  valid &= until(wm, [&] { return s.wrote[0].load(); }, false);
  valid &= mesh->vert_positions()[0].z == before + 1 && denied();
  if (which == 2) {
    WM_jobs_customdata_set(job, new Run{&s, 1}, free_run);
    WM_jobs_start(wm,
                  job); // Stop this run and restart with retained ownership.
  }
  s.release[0] = true;
  if (which == 1) {
    WM_jobs_kill_all_from_owner(wm, &s);
  } else if (which == 2) {
    valid &= until(wm, [&] { return s.wrote[1].load(); });
    valid &= s.init == 2 && s.freed == 1 && denied();
    s.release[1] = true;
    valid &= until(wm, [&] { return s.freed == 2; });
  } else {
    valid &= until(wm, [&] { return s.freed == 1; });
  }
  s.release[0] = s.release[1] = true;
  WM_jobs_kill_all_from_owner(wm,
                              &s); // Empty on success; bounded failure cleanup.
  valid &=
      s.valid && !s.timeout && BKE_mixar_task_admission().reserved_jobs() == 0;
  valid &= s.end == (which == 2 ? 2 : 1) && s.freed == s.end;
  valid &=
      s.canceled == (which == 0 ? 0 : 1) && s.completed == (which == 1 ? 0 : 1);
  valid &= mesh->vert_positions()[0].z == before + (which == 2 ? 2 : 1);
  mesh->vert_positions_for_write()[0].z = before;
  mesh->tag_positions_changed();
  return valid;
}
bool deferred(wmWindowManager *wm, Mesh *mesh, PyObject *mesh_object) {
  State s(mesh);
  const float before = mesh->vert_positions()[0].z;
  bool valid = true;
  {
    BPYTaskHostScope host;
    if (!host.enter()) {
      return false;
    }
    PyObject *bindings = Py_BuildValue("{s:O}", "mesh", mesh_object);
    PyObject *points =
        bindings ? PyObject_GetAttrString(mesh_object, "vertices") : nullptr;
    if (!bindings || !points) {
      Py_XDECREF(bindings);
      Py_XDECREF(points);
      return false;
    }
    std::vector<BPYTaskScript> scripts(10);
    for (auto &script : scripts) {
      script.source = "from mathutils import Matrix\n"
                      "mesh.transform(Matrix.Identity(4))\n"
                      "while True:\n    value = 1 + 1\n";
      script.filename = "<queued-native-job>";
      script.bindings = bindings;
      script.epoch = BKE_mixar_task_access_registry().snapshot().epoch;
      script.mesh = mesh_object;
      script.collection = points;
      script.handle = BKE_mixar_task_publish(mesh->id);
    }
    auto session =
        BPYTaskScriptSession::start(scripts, {nullptr, Clock::now() + 10s});
    Py_XDECREF(bindings);
    Py_DECREF(points);
    if (!session) {
      return false;
    }
    valid &= !session->ready();
    auto *job = make_job(wm, s);
    WM_jobs_start(wm, job);
    for (int i = 0; i < 3; ++i) {
      tick(wm);
      valid &= s.init == 0 && !s.wrote[0];
    }
    valid &= BKE_mixar_task_admission().reserved_jobs() == 1;
    session->cancel();
    session->wait();
    PyObject *result = session->finish();
    valid &= result != nullptr;
    if (result) {
      auto *rows = PyDict_GetItemString(result, "tasks");
      valid &= PyList_GET_SIZE(rows) == 10;
      for (int i = 0; i < PyList_GET_SIZE(rows); ++i) {
        valid &= PyErr_GivenExceptionMatches(
            PyDict_GetItemString(PyList_GET_ITEM(rows, i), "error"),
            PyExc_InterruptedError);
      }
    }
    Py_XDECREF(result);
    tick(wm); // Finishing the batch alone cannot release the outer host.
    valid &= s.init == 0 && !s.wrote[0] && denied();
  }
  // A queued job has priority over a new host even before its next timer tick.
  valid &= denied();
  valid &= until(wm, [&] { return s.wrote[0].load(); });
  s.release[0] = true;
  valid &= until(wm, [&] { return s.freed == 1; });
  WM_jobs_kill_all_from_owner(wm, &s);
  valid &= s.valid && !s.timeout && s.completed == 1 && s.canceled == 0 &&
           mesh->vert_positions()[0].z == before + 1 &&
           BKE_mixar_task_admission().reserved_jobs() == 0;
  mesh->vert_positions_for_write()[0].z = before;
  mesh->tag_positions_changed();
  return valid;
}
} // namespace

PyObject *bpy_mixar_task_jobs_probe(PyObject *, PyObject *mesh_object) {
  if (!BLI_thread_is_main() || !G.background ||
      !BPY_parallel_diagnostic_active() || BPY_parallel_source_active() ||
      BPY_task_host_active() || BPY_task_batch_active() ||
      BKE_mixar_task_admission().reserved_jobs() != 0) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Job probe requires idle fixed diagnostic Main");
    return nullptr;
  }
  const auto *ptr = pyrna_struct_as_ptr(mesh_object, &RNA_Mesh);
  if (!ptr) {
    return nullptr;
  }
  auto *mesh = static_cast<Mesh *>(ptr->data);
  auto *wm = CTX_wm_manager(BPY_context_get());
  if (!wm || mesh->verts_num == 0) {
    PyErr_SetString(PyExc_ValueError,
                    "Job probe requires WM and a nonempty Mesh");
    return nullptr;
  }
  for (int which = 0; which < 4; ++which) {
    if (!simple_case(wm, mesh, which)) {
      PyErr_Format(PyExc_AssertionError, "Native job admission case %d failed",
                   which);
      return nullptr;
    }
  }
  if (!deferred(wm, mesh, mesh_object)) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_AssertionError, "Deferred native job failed");
    }
    return nullptr;
  }
  BPYTaskHostScope recovered;
  if (!recovered.enter()) {
    return nullptr;
  }
  Py_RETURN_TRUE;
}
