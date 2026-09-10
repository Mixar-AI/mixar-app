/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../../../editors/undo/mixar_task_undo_request.hh"
#include "../../BPY_parallel_diagnostic.hh"
#include "../bpy_capi_utils.hh"
#include "../bpy_rna.hh"
#include "../bpy_task_window_loop.hh"
#include "BKE_callbacks.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_admission.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_undo_system.hh"
#include "BLI_threads.h"
#include "DNA_windowmanager_types.h"
#include "ED_undo.hh"
#include "RNA_prototypes.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include <atomic>
#include <cstring>
#include <optional>
#include <thread>

bool BPY_task_undo_action_metadata_probe();

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
bool require(bool valid, const char *where) {
  if (!valid && !PyErr_Occurred()) {
    PyErr_Format(PyExc_AssertionError, "Deferred undo probe failed at %s",
                 where);
  }
  return valid;
}
bool denied(bool failed) {
  const bool valid = failed && PyErr_ExceptionMatches(PyExc_RuntimeError);
  PyErr_Clear();
  return valid;
}
bool execute(PyObject *globals, const char *code) {
  auto *result = PyRun_String(code, Py_file_input, globals, globals);
  const bool valid = result != nullptr;
  Py_XDECREF(result);
  return valid;
}
constexpr const char *setup = R"PY(
import bpy
names_before = {o.name for o in bpy.data.objects}
mesh_names_before = {m.name for m in bpy.data.meshes}
mesh = bpy.data.meshes.new('__DeferredUndoMesh')
mesh.from_pydata([(0,0,0), (1,0,0), (0,1,0)], [], [(0,1,2)])
obj = bpy.data.objects.new('__DeferredUndoObject', mesh)
bpy.context.scene.collection.objects.link(obj)
object_name = obj.name
)PY";
constexpr const char *refresh = R"PY(
obj = bpy.data.objects[object_name]
mesh = obj.data
scene = bpy.context.scene
vertices = mesh.vertices
)PY";
constexpr const char *cleanup = R"PY(
if 'names_before' in globals():
    for value in list(bpy.data.objects):
        if value.name not in names_before:
            bpy.data.objects.remove(value, do_unlink=True)
    for value in list(bpy.data.meshes):
        if value.name not in mesh_names_before:
            bpy.data.meshes.remove(value)
)PY";
struct Globals {
  PyObject *value = PyDict_New();
  ~Globals() {
    auto *error = PyErr_GetRaisedException();
    if (value) {
      execute(value, cleanup);
    }
    Py_XDECREF(value);
    PyErr_Clear();
    PyErr_SetRaisedException(error);
  }
};
bool geometry(PyObject *globals, bool changed) {
  if (!execute(globals, refresh) ||
      PyDict_SetItemString(globals, "changed", changed ? Py_True : Py_False) <
          0) {
    return false;
  }
  return execute(globals, R"PY(
assert len(mesh.vertices) == 3 and len(mesh.polygons) == 1
assert tuple(mesh.vertices[0].co) == ((1.25,0,0) if changed else (0,0,0))
assert tuple(obj.location) == ((0,0,2.5) if changed else (0,0,0))
assert {o.name for o in bpy.data.objects} == names_before | {object_name}
)PY");
}
struct Progress {
  std::atomic<int> edited = 0;
  std::atomic<bool> proceed = false;
};
PyObject *mark(PyObject *self, PyObject *) {
  auto *p =
      static_cast<Progress *>(PyCapsule_GetPointer(self, "undo-transition"));
  if (!p) {
    return nullptr;
  }
  ++p->edited;
  Py_RETURN_NONE;
}
PyObject *proceed(PyObject *self, PyObject *) {
  auto *p =
      static_cast<Progress *>(PyCapsule_GetPointer(self, "undo-transition"));
  if (p) {
    Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
    Py_END_ALLOW_THREADS
  }
  return p ? PyBool_FromLong(p->proceed) : nullptr;
}
PyMethodDef mark_def = {"mark", mark, METH_NOARGS, nullptr};
PyMethodDef proceed_def = {"proceed", proceed, METH_NOARGS, nullptr};
struct Drain {
  bContext *C;
  ~Drain() { BPY_task_window_loop_shutdown(C); }
};
struct Handler {
  bContext *C;
  eCbEvent event;
  bCallbackFuncStore store{};
  int calls = 0, freed = 0;
  std::atomic<int> started = 0;
  uint64_t job_epoch = 0;
  bool valid = true;
  Handler(bContext *C, bool redo)
      : C(C), event(redo ? BKE_CB_EVT_REDO_PRE : BKE_CB_EVT_UNDO_PRE) {
    store.func = callback;
    store.arg = this;
    BKE_callback_add(&store, event);
  }
  ~Handler() {
    WM_jobs_kill_all_from_owner(CTX_wm_manager(C), this);
    BKE_callback_remove(&store, event);
  }
  static void worker(void *data, wmJobWorkerStatus *) {
    ++static_cast<Handler *>(data)->started;
  }
  static void free_job(void *data) {
    auto &self = *static_cast<Handler *>(data);
    ++self.freed;
    self.valid &=
        BKE_mixar_task_admission().transition_active() &&
        BKE_mixar_task_access_registry().snapshot().epoch == self.job_epoch;
  }
  static void callback(Main *, PointerRNA **, int, void *data) {
    auto &self = *static_cast<Handler *>(data);
    ++self.calls;
    const auto gil = PyGILState_Ensure();
    auto *saved = PyErr_GetRaisedException();
    self.valid &= BKE_mixar_task_admission().transition_active() &&
                  !BPY_task_host_active() && !BPY_task_batch_active();
    BPYTaskHostScope host;
    BPYTaskBatchScope batch;
    self.valid &= denied(!host.enter()) && denied(!batch.enter());
    BKE_MixarTaskJobScope job;
    self.valid &= !job && !BKE_mixar_task_admission().jobs_may_start();
    auto *stack = CTX_wm_manager(self.C)->runtime->undo_stack;
    auto *before = stack->step_active;
    const auto epoch = BKE_mixar_task_access_registry().snapshot().epoch;
    ED_undo_pop(self.C); // The first direction ticket was already consumed.
    self.valid &= stack->step_active == before &&
                  BKE_mixar_task_access_registry().snapshot().epoch == epoch &&
                  ED_mixar_task_undo_request(self.C, false, false) ==
                      MixarUndoRequest::Rejected;
    self.job_epoch = epoch;
    auto *wm = CTX_wm_manager(self.C);
    auto *queued = WM_jobs_get(wm, nullptr, &self, "Undo pre callback job",
                               eWM_JobFlag(0), WM_JOB_TYPE_RENDER_PREVIEW);
    WM_jobs_customdata_set(queued, &self, free_job);
    WM_jobs_callbacks(queued, worker, nullptr, nullptr, nullptr);
    WM_jobs_start(wm, queued);
    self.valid &=
        self.started == 0 && BKE_mixar_task_admission().reserved_jobs() == 1;
    PyErr_SetRaisedException(saved);
    PyGILState_Release(gil);
  }
};

std::optional<BPYTaskWindowStep> batch(PyObject *globals, bool edit,
                                       int request, bool persist) {
  auto *C = BPY_context_get();
  auto owner = BPYTaskLifecycle::open();
  if (!owner || !execute(globals, refresh)) {
    return std::nullopt;
  }
  auto *mesh = PyDict_GetItemString(globals, "mesh");
  auto *ptr = pyrna_struct_as_ptr(mesh, &RNA_Mesh);
  if (!ptr) {
    return std::nullopt;
  }
  const auto handle = BKE_mixar_task_publish(*ptr->owner_id);
  const auto epoch = BKE_mixar_task_access_registry().snapshot().epoch;
  auto state = std::make_shared<Progress>();
  auto *capsule = PyCapsule_New(state.get(), "undo-transition", nullptr);
  auto *marked = capsule ? PyCFunction_New(&mark_def, capsule) : nullptr;
  auto *proceeding = capsule ? PyCFunction_New(&proceed_def, capsule) : nullptr;
  std::vector<BPYTaskScript> scripts(10);
  std::vector<PyObject *> bindings;
  bool valid = marked && proceeding;
  for (int i = 0; valid && i < 10; ++i) {
    auto &script = scripts[i];
    script.bindings =
        Py_BuildValue("{s:O,s:O,s:O,s:O,s:O,s:O}", "mesh", mesh, "obj",
                      PyDict_GetItemString(globals, "obj"), "mark", marked,
                      "proceed", proceeding, "edit", edit ? Py_True : Py_False,
                      "interleave", request >= 3 ? Py_True : Py_False);
    bindings.push_back(script.bindings);
    valid = script.bindings != nullptr;
    script.mesh = mesh;
    script.collection = PyDict_GetItemString(globals, "vertices");
    script.scene = PyDict_GetItemString(globals, "scene");
    script.active_object = PyDict_GetItemString(globals, "obj");
    script.handle = handle;
    script.epoch = epoch;
    script.filename = "<deferred-undo-" + std::to_string(i) + ">";
    script.source = R"PY(
if edit:
    for attempt in range(100):
        try:
            obj.location.z += 0.25
            break
        except BlockingIOError:
            pass
    else:
        raise AssertionError('Object edit remained conflicted')
    for attempt in range(100):
        try:
            mesh.vertices[0].co.x += 0.125
            break
        except BlockingIOError:
            pass
    else:
        raise AssertionError('Vertex edit remained conflicted')
mark()
while not proceed():
    pass
if interleave:
    for attempt in range(100):
        try:
            obj.location.z += 0.25
            break
        except BlockingIOError:
            pass
    else:
        raise AssertionError('Second edit remained conflicted')
    mark()
    while proceed():
        pass
)PY";
  }
  BPYTaskScriptPolicy policy{nullptr, Clock::now() + 15s};
  policy.record_undo = edit;
  valid = valid && owner->start(scripts, policy);
  for (auto *value : bindings) {
    Py_XDECREF(value);
  }
  Py_XDECREF(proceeding);
  Py_XDECREF(marked);
  Py_XDECREF(capsule);
  if (!valid) {
    return std::nullopt;
  }
  if (request >= 3) {
    ED_undo_push(nullptr, "Denied ungranted Main checkpoint");
    std::thread foreign([] {
      ED_undo_push(nullptr, "Denied foreign checkpoint");
      ED_undo_group_begin(nullptr);
      ED_undo_group_end(nullptr);
    });
    Py_BEGIN_ALLOW_THREADS foreign.join();
    Py_END_ALLOW_THREADS
  }
  auto *borrowed = owner.get();
  Drain drain{C};
  int completions = 0;
  bool requested = false;
  BPYTaskWindowCompletion complete = [&](PyObject *result, PyObject *error) {
    ++completions;
    valid &=
        result && !error && BPY_task_host_active() && !BPY_task_batch_active();
    if (result) {
      valid &= PyDict_GetItemString(result, "undo_recorded") ==
               (edit ? Py_True : Py_False);
      auto *undo_error = PyDict_GetItemString(result, "undo_error");
      if (undo_error && undo_error != Py_None) {
        PyObject_Print(undo_error, stderr, 0);
      }

      auto *rows = PyDict_GetItemString(result, "tasks");
      valid &= rows && PyList_GET_SIZE(rows) == 10;
      if (rows) {
        for (Py_ssize_t i = 0; i < PyList_GET_SIZE(rows); ++i) {
          auto *failure =
              PyDict_GetItemString(PyList_GET_ITEM(rows, i), "error");
          valid &= request < 0
                       ? failure == Py_None
                       : failure && PyErr_GivenExceptionMatches(
                                        failure, PyExc_InterruptedError);
        }
      }
    }
    valid &= denied(!borrowed->take_action());
    return persist;
  };
  if (!BPY_task_window_loop_submit(owner, complete, state)) {
    return std::nullopt;
  }
  BPYTaskWindowStep result;
  const auto deadline = Clock::now() + 6s;
  while (!result.completed && Clock::now() < deadline) {
    result = BPY_task_window_loop_step(C, [&] {
      if (requested) {
        return;
      }
      if (request >= 3 && state->edited >= 10 && !state->proceed) {
        valid &= execute(globals, "obj.location.y = 42");
        auto *stack = CTX_wm_manager(C)->runtime->undo_stack;
        for (int i = 0; i < (request == 4 ? 4 : 1); ++i) {
          ED_undo_push(C, "User edit during parallel scripts");
        }
        if (request == 4) {
          for (auto *step = static_cast<UndoStep *>(stack->steps.first); step;
               step = step->next) {
            valid &= std::strcmp(step->name, "Before Parallel Scripts") != 0;
          }
        }
        state->proceed = true;
      }
      if (state->edited != (request >= 3 ? 20 : 10)) {
        return;
      }
      if (request < 0) {
        state->proceed = true;
        return;
      }
      valid &= ED_mixar_task_undo_request(C, request == 1, false) ==
               MixarUndoRequest::Deferred;
      requested = true;
      if (request == 2) {
        valid &= ED_mixar_task_undo_request(C, true, false) ==
                 MixarUndoRequest::Deferred;
        WM_exit_request(nullptr,
                        87); // Must not replace the first owned action.
      }
    });
    Py_BEGIN_ALLOW_THREADS std::this_thread::sleep_for(1ms);
    Py_END_ALLOW_THREADS
  }
  valid &= result.completed && completions == 1 &&
           state->edited == (request >= 3 ? 20 : 10) &&
           !BPY_task_host_active() && !BPY_task_window_loop_owned() &&
           !result.exit_code && !result.continuation;
  valid &= bool(result.action) == (request >= 0 && persist);
  valid &= result.failed == !persist;
  if (!valid && !PyErr_Occurred()) {
    PyErr_Format(PyExc_AssertionError,
                 "Undo batch request=%d edits=%d completed=%d completions=%d "
                 "action=%d failed=%d",
                 request, state->edited.load(), int(result.completed),
                 completions, int(bool(result.action)), int(result.failed));
  }
  if (!require(valid, "batch ownership and result")) {
    return std::nullopt;
  }
  return result;
}

bool round(int mode) {
  Globals globals;
  if (!globals.value || !execute(globals.value, setup)) {
    return false;
  }
  auto *C = BPY_context_get();
  if (mode >= 6) {
    struct UndoLimit {
      int saved = U.undosteps;
      ~UndoLimit() { U.undosteps = saved; }
    } limit;
    if (mode == 7) {
      U.undosteps = 2;
    }
    auto result = batch(globals.value, true, mode - 3, true);
    if (!result ||
        !execute(globals.value, "assert tuple(obj.location) == (0,42,5)")) {
      return false;
    }
    if (!result->action->execute(C) || !execute(globals.value, refresh) ||
        !execute(globals.value,
                 "assert tuple(obj.location) == (0,42,2.5)\n"
                 "assert tuple(mesh.vertices[0].co) == (1.25,0,0)")) {
      return false;
    }
    ED_undo_redo(C);
    return execute(globals.value, refresh) &&
           execute(globals.value,
                   "assert tuple(obj.location) == (0,42,5)\n"
                   "assert tuple(mesh.vertices[0].co) == (1.25,0,0)");
  }
  const bool redo = mode == 1 || mode == 3;
  auto result = batch(globals.value, true,
                      redo        ? -1
                      : mode == 5 ? 2
                                  : 0,
                      mode != 2);
  if (!result || !geometry(globals.value, true)) {
    return false;
  }
  if (redo) {
    if (mode == 1) {
      ED_undo_pop(C);
      if (!geometry(globals.value, false)) {
        return false;
      }
    }
    result = batch(globals.value, false, 1, true);
    if (!result) {
      return false;
    }
  }
  if (mode == 2) {
    return require(!result->action, "failed completion suppresses undo");
  }
  if (mode == 4) {
    ED_undo_pop(
        C); // Change the epoch before replay: do not apply stale intent.
    if (!geometry(globals.value, false)) {
      return false;
    }
  }
  const auto epoch = BKE_mixar_task_access_registry().snapshot().epoch;
  auto *mesh = PyDict_GetItemString(globals.value, "mesh");
  auto *ptr = pyrna_struct_as_ptr(mesh, &RNA_Mesh);
  if (!ptr) {
    return false;
  }
  const auto old_handle = BKE_mixar_task_publish(*ptr->owner_id);
  bool applied;
  {
    Handler handler(C, redo);
    applied = result->action->execute(C);
    if (!require(handler.valid &&
                     handler.calls == (mode == 3 || mode == 4 ? 0 : 1) &&
                     handler.started == 0 && handler.freed == handler.calls,
                 "undo callback admission and nested-call rejection")) {
      return false;
    }
  }
  result->action.reset();
  if (mode == 3 || mode == 4) {
    return require(!applied &&
                       BKE_mixar_task_access_registry().snapshot().epoch ==
                           epoch &&
                       geometry(globals.value, mode == 3),
                   "missing or stale redo/undo target");
  }
  if (!require(
          applied &&
              BKE_mixar_task_access_registry().snapshot().epoch != epoch &&
              !BKE_mixar_task_access_registry().contains_handle(old_handle) &&
              geometry(globals.value, redo),
          "replayed scene and expired handle")) {
    return false;
  }
  if (!redo) {
    ED_undo_redo(C);
    return geometry(globals.value, true);
  }
  return true;
}

} // namespace

PyObject *bpy_mixar_task_undo_transition_probe(PyObject *, PyObject *) {
  if (!BLI_thread_is_main() || !G.background ||
      !BPY_parallel_diagnostic_active() || BPY_parallel_source_active()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Deferred undo proof requires isolated fixed Main");
    return nullptr;
  }
  if (!BPY_task_undo_action_metadata_probe()) {
    return nullptr;
  }
  for (int mode = 0; mode < 8; ++mode) {
    if (!round(mode)) {
      return nullptr;
    }
  }
  return PyLong_FromLong(9);
}
