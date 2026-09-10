/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_script.hh"
#include "../mathutils/mathutils_task_matrix.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "bpy_task_admission.hh"
#include "bpy_task_changes.hh"
#include "bpy_task_context.hh"
#include "bpy_task_creation.hh"
#include "bpy_task_execution.hh"
#include "bpy_task_main_dispatch.hh"
#include "bpy_task_main_frame.hh"
#include "bpy_task_object.hh"
#include "bpy_task_output.hh"
#include "bpy_task_roots.hh"
#include "bpy_task_script_internal.hh"
#include "bpy_task_undo.hh"

#include <exception>
#include <memory>
#include <thread>

BPYTaskPreparedScript::~BPYTaskPreparedScript() {
  // Owned Python objects are released attached, after every worker has
  // joined.
  PyObject *saved = PyErr_GetRaisedException();
  Py_XDECREF(code);
  Py_XDECREF(globals);
  Py_XDECREF(result);
  Py_XDECREF(error);
  Py_XDECREF(affected);
  Py_XDECREF(publication_error);
  Py_XDECREF(context);
  Py_XDECREF(matrix_token);
  PyErr_SetRaisedException(saved);
}

namespace {
using Prepared = BPYTaskPreparedScript;

bool prepare(const BPYTaskScript &script, Prepared &task) {
  task.filename = script.filename;
  task.epoch = script.epoch;
  task.checkpoint = script.checkpoint;
  if (script.source.size() > 1024 * 1024 || script.filename.size() > 1024 ||
      script.source.find('\0') != std::string::npos ||
      script.filename.find('\0') != std::string::npos || !script.bindings ||
      !PyDict_CheckExact(script.bindings) ||
      (script.builtins && !PyDict_CheckExact(script.builtins))) {
    PyErr_SetString(PyExc_ValueError, "Invalid trusted script specification");
    return false;
  }
  task.code = Py_CompileString(script.source.c_str(), script.filename.c_str(),
                               Py_file_input);
  if (!task.code) {
    return false;
  }
  Mathutils_task_matrix_prepare();
  task.matrix_token =
      PyObject_CallNoArgs(reinterpret_cast<PyObject *>(&PyBaseObject_Type));
  task.globals = PyDict_Copy(script.bindings);
  PyObject *builtins =
      PyDict_Copy(script.builtins ? script.builtins : PyEval_GetBuiltins());
  PyObject *printer = builtins ? BPY_task_print_new(task.output) : nullptr;
  PyObject *filename = PyUnicode_FromString(script.filename.c_str());
  bool ready =
      task.matrix_token && task.globals && builtins && printer && filename &&
      PyDict_SetItemString(builtins, "print", printer) == 0 &&
      PyDict_SetItemString(task.globals, "__builtins__", builtins) == 0 &&
      PyDict_SetItemString(task.globals, "__file__", filename) == 0 &&
      PyDict_SetItemString(task.globals, "__name__", filename) == 0;
  if (ready && PyDict_GetItemString(task.globals, "__result__")) {
    ready = PyDict_DelItemString(task.globals, "__result__") == 0;
  }
  Py_XDECREF(builtins);
  Py_XDECREF(printer);
  Py_XDECREF(filename);
  if (ready && script.scene) {
    PyObject *selection =
        script.selection ? Py_NewRef(script.selection) : PyTuple_New(0);
    PyObject *arguments =
        selection ? PyTuple_Pack(3, script.scene,
                                 script.active_object ? script.active_object
                                                      : Py_None,
                                 selection)
                  : nullptr;
    Py_XDECREF(selection);
    task.context =
        arguments ? bpy_mixar_task_context(nullptr, arguments) : nullptr;
    Py_XDECREF(arguments);
    ready = task.context != nullptr;
  }
  if (ready) {
    ready = BPY_task_roots_prepare(script, task.roots);
  }
  if (ready && script.allow_creation) {
    task.creation = std::make_unique<BPYTaskCreation>();
    ready =
        task.creation->prepare(script.scene, script.epoch, task.roots.size());
  }
  return ready;
}

void evaluate(Prepared &task, BPYTaskMainDispatcher &dispatcher,
              std::atomic<bool> *cancelled, const BPYTaskScriptPolicy &policy) {
  BPYTaskAdmissionScope admission;
  blender::mixar::parallel::TaskChangeScope changes(task.changes);
  if (task.context && !BPY_task_context_enter(task.context)) {
    return;
  }
  {
    MathutilsTaskMatrixScope matrix_scope(task.matrix_token);
    BPYTaskRootScopes scopes(
        task.roots, dispatcher, task.epoch, task.checkpoint,
        {true, policy.deadline, cancelled, &task.conflicts});
    BPYTaskCreationScope creation(
        task.creation.get(), dispatcher,
        {true, policy.deadline, cancelled, &task.conflicts}, task.checkpoint);
    BPYTaskExecutionScope execution(cancelled, policy.deadline, task.code);
    PyObject *evaluated = nullptr;
    if (execution.enter()) {
      task.execution_started = true;
      evaluated = PyEval_EvalCode(task.code, task.globals, task.globals);
    }
    if (!execution.finish()) {
      Py_CLEAR(evaluated);
    }
    task.execution_events = execution.events();
    if (evaluated) {
      Py_DECREF(evaluated);
      const int found =
          PyDict_GetItemStringRef(task.globals, "__result__", &task.result);
      if (found == 0) {
        task.result = Py_NewRef(Py_None);
      }
    }
  }
  if (task.context) {
    // Restore the original exception after native context cleanup. If cleanup
    // itself fails, retain the original as context rather than hiding it.
    PyObject *original = PyErr_GetRaisedException();
    if (!BPY_task_context_exit(task.context)) {
      Py_CLEAR(task.result);
      PyObject *cleanup = PyErr_GetRaisedException();
      if (cleanup) {
        PyException_SetContext(cleanup, original);
        original = cleanup;
      }
    }
    PyErr_SetRaisedException(original);
  }
}

} // namespace

struct BPYTaskScriptSession::State {
  // Declared first: admission is released last on failed preflight cleanup.
  std::unique_ptr<BPYTaskBatchScope> batch;
  std::vector<std::unique_ptr<BPYTaskPreparedScript>> tasks;
  std::vector<std::thread> threads;
  std::unique_ptr<BPYTaskMainDispatcher> dispatcher;
  std::shared_ptr<BPYTaskNodeValueActivity> node_activity =
      std::make_shared<BPYTaskNodeValueActivity>();
  BPYTaskScriptPolicy policy;
  BPYTaskUndo undo;
  std::atomic<int> active = 0;
  std::atomic<bool> launch_failed = false, own_cancel = false;
  std::atomic<bool> *cancelled;
  std::exception_ptr launch_failure;
  std::chrono::steady_clock::time_point started_at;
  bool started = false, finishing = false, finalized = false;
  PyObject *result = nullptr, *error = nullptr;
  explicit State(const BPYTaskScriptPolicy &policy)
      : policy(policy), undo(policy.record_undo),
        cancelled(policy.cancelled ? policy.cancelled : &own_cancel) {}
  ~State() {
    Py_XDECREF(result);
    Py_XDECREF(error);
  }

  bool publish_pending() {
    BLI_assert(BLI_thread_is_main() && BPY_task_main_access_active());
    // Retire every task's aliases before any invariant update or Main action.
    for (const auto &task : tasks) {
      if (task->creation && task->creation->materials &&
          !BPY_task_node_links_drain(*task->creation->materials->nodes)) { return false; }
    }
    // A granted frame or dispatcher barrier excludes every native worker.
    // No journal lock crosses RNA/DEG calls. Share the cursor so a later frame
    // does not publish the same revision again, and never acknowledge failures.
    for (const auto &task : tasks) {
      if (!BPY_task_changes_publish_frame(task->changes, task->roots,
                                          task->creation.get(),
                                          task->frame_publication_revision) ||
          (task->creation && !task->creation->publish(true))) {
        return false;
      }
    }
    return true;
  }

  void worker(size_t i) {
    auto &task = *tasks[i];
    task.thread = std::this_thread::get_id();
    const auto gil = PyGILState_Ensure();
    if (launch_failed || cancelled->load()) {
      PyErr_SetString(PyExc_InterruptedError,
                      "Script cancelled before execution");
    } else if (std::chrono::steady_clock::now() >= policy.deadline) {
      PyErr_SetString(PyExc_TimeoutError,
                      "Script deadline expired before execution");
    } else {
      evaluate(task, *dispatcher, cancelled, policy);
    }
    if (!task.result) {
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_RuntimeError, "Script returned no outcome");
      }
      task.error = PyErr_GetRaisedException();
      if (policy.on_failure) {
        policy.on_failure(policy.failure_data);
      }
    }
    task.output->close();
    PyGILState_Release(gil);
    --active;
    dispatcher->wake();
  }
};

namespace {
bool session_main() {
  if (!BLI_thread_is_main() ||
      BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Script session requires Main without pins");
    return false;
  }
  return true;
}
} // namespace

BPYTaskScriptSession::BPYTaskScriptSession(std::unique_ptr<State> state)
    : state_(std::move(state)) {}
BPYTaskScriptSession::~BPYTaskScriptSession() {
  // Internal owner contract: destruction cannot abandon threads or release
  // admission under them. Interactive owners must poll/finalize before release.
  BLI_assert(BLI_thread_is_main());
  BLI_assert(!BKE_mixar_task_lifetime_domain().current_thread_pinned());
  PyObject *original = PyErr_GetRaisedException();
  if (state_->started && !state_->finalized) {
    cancel();
    wait();
    Py_XDECREF(finish());
    PyErr_Clear();
  }
  state_.reset();
  PyErr_SetRaisedException(original);
}

std::unique_ptr<BPYTaskScriptSession>
BPYTaskScriptSession::start(const std::vector<BPYTaskScript> &scripts,
                            const BPYTaskScriptPolicy &policy) {
  if (!session_main()) {
    return nullptr;
  }
  if (scripts.empty() || scripts.size() > 64) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Script batch requires Main, no pins and 1..64 tasks");
    return nullptr;
  }
  std::unique_ptr<BPYTaskScriptSession> session;
  try {
    session.reset(new BPYTaskScriptSession(std::make_unique<State>(policy)));
    auto &state = *session->state_;
    state.batch = std::make_unique<BPYTaskBatchScope>();
    if (!state.batch->enter()) {
      return nullptr;
    }
    // This session owns batch admission and has not launched any workers.
    // End the grant before launch, not when start eventually returns.
    BPYTaskMainAccessScope preparing;
    state.tasks.reserve(scripts.size());
    state.threads.reserve(scripts.size());
    for (const auto &script : scripts) {
      auto task = std::make_unique<BPYTaskPreparedScript>();
      if (!prepare(script, *task)) {
        return nullptr;
      }
      if (task->creation) {
        task->creation->materials->nodes->activity = state.node_activity;
      }
      state.tasks.push_back(std::move(task));
    }
    state.dispatcher = std::make_unique<BPYTaskMainDispatcher>(
        64, [&state] { return state.publish_pending(); });
    if (!state.undo.begin()) {
      return nullptr;
    }
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
    return nullptr;
  }
  auto &state = *session->state_;
  state.started_at = std::chrono::steady_clock::now();
  state.started = true;
  Py_BEGIN_ALLOW_THREADS try {
    for (size_t i = 0; i < state.tasks.size(); ++i) {
      ++state.active;
      try {
        if (policy.launch_checkpoint) {
          policy.launch_checkpoint(i, state.active,
                                   policy.launch_checkpoint_data);
        }
        // No reference to the caller's source vector or policy stack escapes.
        state.threads.emplace_back([owner = &state, i] { owner->worker(i); });
        state.tasks[i]->launched = true;
      } catch (...) {
        --state.active;
        throw;
      }
    }
  } catch (...) {
    state.launch_failure = std::current_exception();
    state.launch_failed = true;
    *state.cancelled = true;
    if (state.policy.on_failure) {
      state.policy.on_failure(state.policy.failure_data);
    }
  }
  Py_END_ALLOW_THREADS return session;
}

bool BPYTaskScriptSession::ready() const { return state_->active.load() == 0; }
bool BPYTaskScriptSession::finished() const { return state_->finalized; }
bool BPYTaskScriptSession::poll() {
  if (!session_main()) {
    return false;
  }
  if (!ready()) {
    state_->dispatcher->poll();
  }
  return ready();
}
bool BPYTaskScriptSession::publish_frame() {
  if (!session_main()) {
    return false;
  }
  if (!BPY_task_main_frame_busy() || !BPY_task_main_access_active() ||
      state_->finishing || state_->finalized) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Frame publication requires a running Main frame");
    return false;
  }
  return state_->publish_pending();
}

void BPYTaskScriptSession::cancel() {
  if (session_main() && !state_->finalized) {
    *state_->cancelled = true;
  }
}
void BPYTaskScriptSession::wait() {
  if (!session_main()) {
    return;
  }
  if (BPY_task_main_frame_busy()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Wait for script workers outside Main frames");
    return;
  }
  while (!ready()) {
    state_->dispatcher->pump();
    Py_BEGIN_ALLOW_THREADS state_->dispatcher->wait_for_activity(
        std::chrono::milliseconds(2));
    Py_END_ALLOW_THREADS
  }
}
PyObject *BPYTaskScriptSession::finish() {
  if (!session_main()) {
    return nullptr;
  }
  if (BPY_task_main_frame_busy()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Finalize script workers outside Main frames");
    return nullptr;
  }
  auto &state = *state_;
  if (state.finishing) {
    PyErr_SetString(PyExc_RuntimeError, "Script session is already finalizing");
    return nullptr;
  }
  if (!ready()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Script session still has live workers");
    return nullptr;
  }
  if (!state.finalized) {
    state.finishing = true;
    Py_BEGIN_ALLOW_THREADS for (auto &thread : state.threads) { thread.join(); }
    Py_END_ALLOW_THREADS
        // All workers have joined. Publication, undo and Python reference
        // cleanup may use Main RNA; this grant cannot escape the finalization
        // interval.
        BPYTaskMainAccessScope finalizing;
    state.dispatcher->close();
    for (const auto &task : state.tasks) {
      if (task->creation && task->creation->materials &&
          !BPY_task_node_links_drain(*task->creation->materials->nodes)) {
        task->publication_error = PyErr_GetRaisedException();
      }
    }
    for (const auto &task : state.tasks) {
      task->output->close();
      task->affected = BPY_task_changes_publish(task->changes, task->roots,
                                                task->creation.get());
      if (!task->affected) {
        auto *error = PyErr_GetRaisedException();
        if (!task->publication_error) { task->publication_error = error; }
        else { Py_XDECREF(error); }
      }
      if (task->creation && !task->creation->publish()) {
        auto *error = PyErr_GetRaisedException();
        if (!task->publication_error) {
          task->publication_error = error;
        } else {
          Py_XDECREF(error);
        }
      }
    }
    const double wall = std::chrono::duration<double>(
                            std::chrono::steady_clock::now() - state.started_at)
                            .count();
    PyObject *undo_error = state.undo.finish();
    PyObject *launch_error = BPY_task_launch_exception(state.launch_failure);
    try {
      state.result = BPY_task_scripts_collect(
          state.tasks, wall, state.dispatcher->snapshot().executed,
          state.undo.recorded(), undo_error, launch_error);
      if (state.result && !state.node_activity->append_result(state.result)) {
        Py_CLEAR(state.result);
      }
    } catch (const std::bad_alloc &) {
      PyErr_NoMemory();
    }
    Py_DECREF(undo_error);
    Py_DECREF(launch_error);
    if (!state.result) {
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_RuntimeError,
                        "Script session produced no outcome");
      }
      state.error = PyErr_GetRaisedException();
    }
    state.tasks.clear();
    state.batch.reset();
    state.finishing = false;
    state.finalized = true;
  }
  if (state.error) {
    PyErr_SetRaisedException(Py_NewRef(state.error));
    return nullptr;
  }
  return Py_XNewRef(state.result);
}

PyObject *BPY_task_scripts_run(const std::vector<BPYTaskScript> &scripts,
                               const BPYTaskScriptPolicy &policy) {
  auto session = BPYTaskScriptSession::start(scripts, policy);
  if (!session) {
    return nullptr;
  }
  session->wait();
  return session->finish();
}
