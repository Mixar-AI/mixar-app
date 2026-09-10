/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../BPY_extern_run.hh"
#include "../BPY_parallel_diagnostic.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "bpy_capi_utils.hh"
#include "bpy_task_admission.hh"
#include "bpy_task_main_frame.hh"
#include "bpy_task_source.hh"
#include <cstring>
#include <limits>

namespace {
struct Host {
  uint64_t id;
  BPYTaskHostScope ownership; // Released after the contained session.
  std::unique_ptr<BPYTaskScriptSession> session;
  explicit Host(uint64_t id) : id(id) {}
};
// Only Main may access this registry. Python handles are immutable integers;
// dropping one on any thread cannot run Blender cleanup or release ownership.
std::unique_ptr<Host> active;
uint64_t next_id = 1;
bool in_api = false;
// Main-only, scoped to the installed fixed regression program. No Python API
// or environment variable can enable this admission in a normal app.
bool in_probe = false;

struct Entry {
  bool entered = false;
  bool enter() {
    if (BPY_task_main_frame_busy()) {
      PyErr_SetString(
          PyExc_RuntimeError,
          "Source control requires a scheduler boundary outside Main frames");
      return false;
    }
    if (!BLI_thread_is_main() || !G.background ||
        !(BPY_parallel_source_active() || in_probe) ||
        BKE_mixar_task_lifetime_domain().current_thread_pinned()) {
      PyErr_SetString(
          PyExc_RuntimeError,
          "Source control requires isolated source Main without pins");
      return false;
    }
    if (in_api) {
      PyErr_SetString(PyExc_RuntimeError, "Source control is not reentrant");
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

Host *resolve(PyObject *token) {
  if (!PyLong_CheckExact(token)) {
    PyErr_SetString(PyExc_TypeError,
                    "Source host handle must be an exact integer");
    return nullptr;
  }
  const auto id = PyLong_AsUnsignedLongLong(token);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (!active || active->id != id) {
    PyErr_SetString(PyExc_ReferenceError,
                    "Source host handle is closed or stale");
    return nullptr;
  }
  return active.get();
}

PyObject *open_host() {
  if (active || BPY_task_host_active() ||
      next_id == std::numeric_limits<uint64_t>::max()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Source host requires idle admission and an unused handle");
    return nullptr;
  }
  PyObject *token = PyLong_FromUnsignedLongLong(next_id);
  if (!token) {
    return nullptr;
  }
  try {
    auto host = std::make_unique<Host>(next_id);
    if (!host->ownership.enter()) {
      Py_DECREF(token);
      return nullptr;
    }
    ++next_id;
    active = std::move(host);
    return token;
  } catch (const std::bad_alloc &) {
    Py_DECREF(token);
    return PyErr_NoMemory();
  }
}
} // namespace

bool BPY_task_source_host_active() { return active != nullptr; }

PyObject *bpy_mixar_task_source_control(PyObject *, PyObject *args) {
  Entry entry;
  if (!entry.enter()) {
    return nullptr;
  }
  const auto count = PyTuple_GET_SIZE(args);
  if (count < 1 || !PyUnicode_CheckExact(PyTuple_GET_ITEM(args, 0))) {
    PyErr_SetString(PyExc_TypeError,
                    "Source control requires an operation string");
    return nullptr;
  }
  Py_ssize_t length;
  const char *operation =
      PyUnicode_AsUTF8AndSize(PyTuple_GET_ITEM(args, 0), &length);
  if (!operation) {
    return nullptr;
  }
  if (length > 16 || std::strlen(operation) != size_t(length)) {
    PyErr_SetString(PyExc_ValueError, "Invalid source control operation");
    return nullptr;
  }
  const bool opening = std::strcmp(operation, "open") == 0;
  const bool starting = std::strcmp(operation, "start") == 0;
  if (count != (opening ? 1 : starting ? 5 : 2)) {
    PyErr_SetString(PyExc_TypeError, "Incorrect source control argument count");
    return nullptr;
  }
  if (opening) {
    return open_host();
  }
  Host *host = resolve(PyTuple_GET_ITEM(args, 1));
  if (!host) {
    return nullptr;
  }
  if (starting) {
    if (host->session) {
      PyErr_SetString(PyExc_RuntimeError, "Source host already has a batch");
      return nullptr;
    }
    // Do not invoke a user __float__ while registry ownership is in flight.
    PyObject *seconds = PyTuple_GET_ITEM(args, 4);
    if (!PyLong_CheckExact(seconds) && !PyFloat_CheckExact(seconds)) {
      PyErr_SetString(PyExc_TypeError,
                      "Source deadline must be an exact number");
      return nullptr;
    }
    PyObject *prepared = PyTuple_GetSlice(args, 2, 5);
    if (!prepared) {
      return nullptr;
    }
    std::vector<BPYTaskScript> scripts;
    BPYTaskScriptPolicy policy{};
    const bool valid = BPY_task_sources_prepare(prepared, scripts, policy);
    Py_DECREF(prepared);
    if (!valid) {
      return nullptr;
    }
    host->session = BPYTaskScriptSession::start(scripts, policy);
    if (!host->session) {
      return nullptr;
    }
    Py_RETURN_NONE;
  }
  if (std::strcmp(operation, "close") == 0) {
    if (host->session && !host->session->finished()) {
      PyErr_SetString(PyExc_RuntimeError,
                      "Finish the source batch before closing its host");
      return nullptr;
    }
    active.reset();
    Py_RETURN_NONE;
  }
  if (std::strcmp(operation, "poll") != 0 &&
      std::strcmp(operation, "cancel") != 0 &&
      std::strcmp(operation, "finish") != 0) {
    PyErr_SetString(PyExc_ValueError, "Unknown source control operation");
    return nullptr;
  }
  if (!host->session) {
    PyErr_SetString(PyExc_RuntimeError, "Source host has no batch");
    return nullptr;
  }
  if (std::strcmp(operation, "finish") == 0) {
    return host->session->finish();
  }
  if (std::strcmp(operation, "cancel") == 0) {
    host->session->cancel();
    if (PyErr_Occurred()) {
      return nullptr;
    }
    Py_RETURN_NONE;
  }
  const bool ready = host->session->poll();
  return PyErr_Occurred() ? nullptr : PyBool_FromLong(ready);
}

void BPY_parallel_source_cleanup(bContext *C) {
  if (!active) {
    return;
  }
  BLI_assert(BLI_thread_is_main() && C && !in_api);
  PyGILState_STATE gil;
  bpy_context_set(C, &gil);
  PyObject *original = PyErr_GetRaisedException();
  in_api = true;
  // Move ownership out first; no reentrant API may find a dying registry row.
  auto host = std::move(active);
  if (host->session && !host->session->finished()) {
    host->session->cancel();
    host->session->wait();
    Py_XDECREF(host->session->finish());
    PyErr_Clear();
  }
  host.reset();
  in_api = false;
  PyErr_SetRaisedException(original);
  bpy_context_clear(C, &gil);
}

bool BPY_parallel_source_host_probe(bContext *C) {
  if (!BLI_thread_is_main() || !G.background ||
      !BPY_parallel_diagnostic_active() || BPY_parallel_source_active() ||
      in_probe || in_api || active || BPY_task_host_active()) {
    return false;
  }
  in_probe = true;
  const bool result = BPY_run_string_exec(C, nullptr, R"PY(
import bpy, importlib.util
from pathlib import Path
path = Path(bpy.utils.resource_path('LOCAL')) / 'scripts/mixar/modules/space_mixie_chat/tests/parallel_source_host_probe.py'
spec = importlib.util.spec_from_file_location('_mixar_source_host_probe', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.run()
)PY");
  in_probe = false;
  return result;
}
