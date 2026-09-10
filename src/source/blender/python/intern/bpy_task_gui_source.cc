/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_gui_source.hh"
#include "../BPY_parallel_diagnostic.hh"
#include "BKE_context.hh"
#include "BKE_mixar_task_admission.hh"
#include "BLI_listbase.h"
#include "BLI_threads.h"
#include "DNA_scene_types.h"
#include "DNA_windowmanager_types.h"
#include "bpy_capi_utils.hh"
#include "bpy_task_source.hh"
#include "bpy_task_window_loop.hh"
#include <algorithm>
#include <limits>
#include <map>
#include <string>

namespace {
constexpr Py_ssize_t max_payload = 5 * 1024 * 1024;
constexpr Py_ssize_t max_receipt = 8 * 1024 * 1024;
struct Decref {
  void operator()(PyObject *value) const { Py_XDECREF(value); }
};
using Owned = std::unique_ptr<PyObject, Decref>;
using SharedPython = std::shared_ptr<PyObject>;
struct Job {
  uint64_t id;
  std::string state = "queued", receipt, error;
  explicit Job(uint64_t id) : id(id) {}
};
// Main-only native metadata. Keeping/dropping a Python integer never owns a
// running session and can never trigger Blender cleanup on a foreign thread.
std::shared_ptr<Job> current;
std::map<uint64_t, std::shared_ptr<Job>> retained;
uint64_t next_id = 1;
bool in_api = false;
struct Entry {
  bool entered = false;
  bool enter() {
    if (!BLI_thread_is_main() || !BPY_parallel_gui_no_gil() || in_api) {
      PyErr_SetString(
          PyExc_RuntimeError,
          "GUI source control requires opted-in Main without reentry");
      return false;
    }
    in_api = entered = true;
    return true;
  }
  ~Entry() {
    if (entered) {
      in_api = false;
    }
  }
};
void failure(Job &job, PyObject *completion = nullptr) {
  job.state = "failed";
  job.error = "GUI source operation failed";
  Owned error(PyErr_GetRaisedException());
  if (error) {
    Owned message(PyObject_Str(error.get()));
    if (message) {
      Py_ssize_t size;
      const char *text = PyUnicode_AsUTF8AndSize(message.get(), &size);
      if (text) {
        job.error.assign(text, std::min<Py_ssize_t>(size, 16384));
      }
    }
    PyErr_Clear();
    if (completion) {
      // Pre-launch admission failures use the same structured receipt as
      // completed batches. Preserve the original error for the owning loop.
      Owned output(PyObject_CallFunctionObjArgs(completion, Py_None, error.get(), nullptr));
      if (output && PyUnicode_CheckExact(output.get())) {
        Py_ssize_t size;
        const char *text = PyUnicode_AsUTF8AndSize(output.get(), &size);
        if (text && size <= max_receipt) { job.receipt.assign(text, size); }
      }
      PyErr_Clear();
    }
    PyErr_SetRaisedException(error.release());
  }
}
struct Request : BPYTaskWindowRequest {
  unsigned scene_uid, wm_uid;
  int window_id;
  std::string payload;
  std::shared_ptr<Job> job;
  std::chrono::steady_clock::time_point admission_deadline =
      std::chrono::steady_clock::now() + std::chrono::seconds(30);
  Request(unsigned scene_uid, unsigned wm_uid, int window_id,
          std::string payload, std::shared_ptr<Job> job)
      : scene_uid(scene_uid), wm_uid(wm_uid), window_id(window_id),
        payload(std::move(payload)), job(std::move(job)) {}
  ~Request() override {
    // Also covers epoch rejection and shutdown before start. Native data only.
    if (job->state == "queued") {
      job->state = "discarded";
    }
    if (job->state == "starting") {
      job->state = "failed";
    }
  }
  bool ready() override {
    return BKE_mixar_task_admission().reserved_jobs() == 0 ||
           std::chrono::steady_clock::now() >= admission_deadline;
  }
  bool start(bContext *C) override {
    job->state = "starting";
    Scene *scene = CTX_data_scene(C);
    auto *wm = CTX_wm_manager(C);
    wmWindow *origin = nullptr;
    if (wm && wm->id.session_uid == wm_uid) {
      LISTBASE_FOREACH(wmWindow *, window, &wm->windows) {
        if (window->winid == window_id) {
          origin = window;
          break;
        }
      }
    }
    // The outer loop can retain another window's context (e.g. Agent Bubble).
    // Resolve the submitting window anew; never retain/dereference its pointer.
    if (!scene || scene->id.session_uid != scene_uid || !origin ||
        !origin->scene || origin->scene->id.session_uid != scene_uid) {
      PyErr_SetString(PyExc_ReferenceError,
                      "Queued batch belongs to a different scene");
      failure(*job);
      return false;
    }
    if (BKE_mixar_task_admission().reserved_jobs() != 0) {
      PyErr_SetString(PyExc_TimeoutError,
                      "Native scene jobs did not drain before GUI admission");
      failure(*job);
      return false;
    }
    auto owner = BPYTaskLifecycle::open();
    if (!owner) {
      failure(*job);
      return false;
    }
    Owned prepared;
    SharedPython completion;
    {
      struct Context {
        bContext *C;
        explicit Context(bContext *C) : C(C) { bpy_context_set(C, nullptr); }
        ~Context() { bpy_context_clear(C, nullptr); }
      } context(C);
      Owned module(PyImport_ImportModule(
          "mixar.modules.space_mixie_chat.core.parallel_gui_batch"));
      Owned prepare(module ? PyObject_GetAttrString(module.get(), "_prepare")
                           : nullptr);
      completion = SharedPython(
          module ? PyObject_GetAttrString(module.get(), "_complete") : nullptr,
          Decref{});
      Owned text(PyUnicode_FromStringAndSize(payload.data(), payload.size()));
      if (prepare && completion && text && !PyErr_Occurred()) {
        prepared.reset(PyObject_CallOneArg(prepare.get(), text.get()));
      }
    } // No outer context interval spans worker execution.
    std::vector<BPYTaskScript> scripts;
    BPYTaskScriptPolicy policy{};
    if (!prepared || PyErr_Occurred() ||
        !BPY_task_sources_prepare(prepared.get(), scripts, policy) ||
        !owner->start(scripts, policy)) {
      failure(*job, completion.get());
      return false;
    }
    auto state = job;
    bool submitted = BPY_task_window_loop_submit(owner, [state, completion](
                                                            PyObject *batch,
                                                            PyObject *error) {
      struct CompletionGuard {
        Job &job;
        ~CompletionGuard() {
          if (job.state == "running") {
            job.state = "failed";
          }
        }
      } guard{*state};
      Owned output(PyObject_CallFunctionObjArgs(
          completion.get(), batch ? batch : Py_None, error ? error : Py_None,
          nullptr));
      if (!output || !PyUnicode_CheckExact(output.get())) {
        if (!PyErr_Occurred()) {
          PyErr_SetString(PyExc_TypeError, "GUI completion requires JSON text");
        }
        failure(*state);
        return false;
      }
      Py_ssize_t size;
      const char *text = PyUnicode_AsUTF8AndSize(output.get(), &size);
      if (!text || size > max_receipt) {
        if (!PyErr_Occurred()) {
          PyErr_SetString(PyExc_ValueError, "GUI receipt exceeds byte limit");
        }
        failure(*state);
        return false;
      }
      state->receipt.assign(text, size);
      state->state = error ? "failed" : "finished";
      return true;
    });
    if (!submitted) {
      failure(*job);
      return false;
    }
    job->state = "running";
    return true;
  }
};
} // namespace

PyObject *bpy_mixar_task_gui_control(PyObject *, PyObject *args) {
  Entry entry;
  if (!entry.enter()) {
    return nullptr;
  }
  if (PyTuple_GET_SIZE(args) != 2 ||
      !PyUnicode_CheckExact(PyTuple_GET_ITEM(args, 0))) {
    PyErr_SetString(PyExc_TypeError,
                    "GUI control requires operation and value");
    return nullptr;
  }
  Py_ssize_t length;
  const char *text =
      PyUnicode_AsUTF8AndSize(PyTuple_GET_ITEM(args, 0), &length);
  if (!text) {
    return nullptr;
  }
  if (length < 1 || length > 16) {
    PyErr_SetString(PyExc_ValueError, "Invalid GUI control operation");
    return nullptr;
  }
  PyObject *value = PyTuple_GET_ITEM(args, 1);
  try {
    const std::string operation(text, length);
    if (operation == "submit") {
      if (!PyUnicode_CheckExact(value)) {
        PyErr_SetString(PyExc_TypeError,
                        "GUI submission requires exact JSON text");
        return nullptr;
      }
      const char *payload = PyUnicode_AsUTF8AndSize(value, &length);
      if (!payload) {
        return nullptr;
      }
      if (length < 1 || length > max_payload ||
          next_id == std::numeric_limits<uint64_t>::max()) {
        PyErr_SetString(PyExc_ValueError,
                        "Invalid GUI payload size or exhausted handles");
        return nullptr;
      }
      Owned token(PyLong_FromUnsignedLongLong(next_id));
      if (!token) {
        return nullptr;
      }
      auto job = std::make_shared<Job>(next_id);
      auto *context = BPY_context_get();
      Scene *scene = context ? CTX_data_scene(context) : nullptr;
      auto *wm = context ? CTX_wm_manager(context) : nullptr;
      auto *window = context ? CTX_wm_window(context) : nullptr;
      if (!scene || !wm || !window) {
        PyErr_SetString(PyExc_RuntimeError,
                        "GUI submission requires an active scene and window");
        return nullptr;
      }
      std::unique_ptr<BPYTaskWindowRequest> request = std::make_unique<Request>(
          scene->id.session_uid, wm->id.session_uid, window->winid,
          std::string(payload, length), job);
      if (!BPY_task_window_loop_schedule(request)) {
        return nullptr;
      }
      current = std::move(job);
      ++next_id;
      return token.release();
    }
    if (operation != "status" && operation != "cancel" &&
        operation != "retain" && operation != "release") {
      PyErr_SetString(PyExc_ValueError, "Unknown GUI control operation");
      return nullptr;
    }
    if (!PyLong_CheckExact(value)) {
      PyErr_SetString(PyExc_TypeError, "GUI handle must be an exact integer");
      return nullptr;
    }
    const auto id = PyLong_AsUnsignedLongLong(value);
    if (PyErr_Occurred()) {
      return nullptr;
    }
    const auto found = retained.find(id);
    auto job = found != retained.end()
                   ? found->second
                   : (current && current->id == id ? current : nullptr);
    if (!job) {
      PyErr_SetString(PyExc_ReferenceError, "GUI handle is stale or unknown");
      return nullptr;
    }
    if (operation == "retain") {
      if (found == retained.end() && retained.size() >= 8) {
        PyErr_SetString(
            PyExc_RuntimeError,
            "Release retained GUI receipts before retaining another");
        return nullptr;
      }
      retained[id] = job;
      Py_RETURN_NONE;
    }
    if (operation == "release") {
      if (job->state == "queued" || job->state == "starting" ||
          job->state == "running") {
        PyErr_SetString(PyExc_RuntimeError, "Cannot release a live GUI batch");
        return nullptr;
      }
      retained.erase(id);
      if (current == job) {
        current.reset();
      }
      Py_RETURN_NONE;
    }
    if (operation == "cancel") {
      if (job->state == "queued" || job->state == "running") {
        if (job != current) {
          PyErr_SetString(PyExc_RuntimeError,
                          "Live GUI batch ownership changed");
          return nullptr;
        }
        if (!BPY_task_window_loop_cancel()) {
          return nullptr;
        }
        if (job->state == "discarded") {
          job->state = "cancelled";
        }
      }
      Py_RETURN_NONE;
    }
    return Py_BuildValue("{s:s,s:s,s:s}", "state", job->state.c_str(),
                         "receipt", job->receipt.c_str(), "error",
                         job->error.c_str());
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
}
