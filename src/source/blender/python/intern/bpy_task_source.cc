/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_source.hh"
#include "../BPY_parallel_diagnostic.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "DNA_ID.h"
#include "RNA_prototypes.hh"
#include "bpy_rna.hh"
#include "bpy_task_admission.hh"
#include "bpy_task_roots.hh"
#include "bpy_task_script.hh"
#include <cmath>

namespace {
bool declared_roots(PyObject *record, BPYTaskScript &script) {
  PyObject *roots = PyDict_GetItemString(record, "roots");
  if (!roots) {
    return true;
  }
  PyObject *active = PyDict_GetItemString(record, "active_object");
  PyObject *selection = PyDict_GetItemString(record, "selection");
  if (!PyTuple_CheckExact(roots) ||
      PyTuple_GET_SIZE(roots) > BPY_TASK_MAX_ROOTS || !active || !selection ||
      !PyTuple_CheckExact(selection)) {
    PyErr_SetString(PyExc_ValueError,
                    "Invalid prepared roots or owned context");
    return false;
  }
  script.active_object = active;
  script.selection = selection;
  script.additional_roots.reserve(PyTuple_GET_SIZE(roots));
  for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(roots); ++i) {
    PyObject *row = PyTuple_GET_ITEM(roots, i);
    if (!PyTuple_CheckExact(row) || PyTuple_GET_SIZE(row) != 3) {
      PyErr_SetString(PyExc_ValueError,
                      "Expected an Object/Mesh/vertices root triple");
      return false;
    }
    PyObject *object = PyTuple_GET_ITEM(row, 0);
    PyObject *mesh = PyTuple_GET_ITEM(row, 1);
    PyObject *vertices = PyTuple_GET_ITEM(row, 2);
    const PointerRNA *ptr = pyrna_struct_as_ptr(mesh, &RNA_Mesh);
    if (!ptr) {
      return false;
    }
    if (!ptr->owner_id || ptr->data != ptr->owner_id) {
      PyErr_SetString(PyExc_ValueError, "Declared Mesh must own a native ID");
      return false;
    }
    const auto handle = BKE_mixar_task_publish(*ptr->owner_id);
    if (!handle) {
      PyErr_SetString(PyExc_RuntimeError, "Could not publish declared Mesh");
      return false;
    }
    // Complete native Main/ID, collection and Object/Mesh identity validation
    // belongs to runner preflight, which finishes before any worker launches.
    script.additional_roots.push_back({mesh, vertices, object, handle});
  }
  return true;
}
} // namespace

/** C++ ownership survives Python exceptions without exposing begin/end tokens.
 */
PyObject *bpy_mixar_task_source_session(PyObject *, PyObject *callback) {
  if (!BLI_thread_is_main() || !G.background || !BPY_parallel_source_active()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Source host sessions require isolated source Main");
    return nullptr;
  }
  if (!PyCallable_Check(callback)) {
    PyErr_SetString(PyExc_TypeError, "Source host session requires a callable");
    return nullptr;
  }
  BPYTaskHostScope host;
  if (!host.enter()) {
    return nullptr;
  }
  return PyObject_CallNoArgs(callback);
}

/** Bridge for the installed Main admission controller. Never callable by a
 * worker, normal startup, or the fixed diagnostic. The controller owns source
 * validation and capability construction before invoking this native layer. */
PyObject *bpy_mixar_task_sources_run(PyObject *, PyObject *args) {
  if (!BLI_thread_is_main() || !G.background || !BPY_parallel_source_active()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "External batches require isolated source Main");
    return nullptr;
  }
  if (!BPY_task_host_active() || BPY_task_batch_active() ||
      BPY_task_source_host_active()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "External batches require an idle source host session");
    return nullptr;
  }
  std::vector<BPYTaskScript> scripts;
  BPYTaskScriptPolicy policy{};
  return BPY_task_sources_prepare(args, scripts, policy)
             ? BPY_task_scripts_run(scripts, policy)
             : nullptr;
}

bool BPY_task_sources_prepare(PyObject *args,
                              std::vector<BPYTaskScript> &scripts,
                              BPYTaskScriptPolicy &policy) {
  PyObject *records, *scene;
  double seconds;
  if (!PyArg_ParseTuple(args, "OOd", &records, &scene, &seconds)) {
    return false;
  }
  if (!PyList_CheckExact(records) || PyList_GET_SIZE(records) < 1 ||
      PyList_GET_SIZE(records) > 64 || !std::isfinite(seconds) ||
      seconds <= 0 || seconds > 300) {
    PyErr_SetString(PyExc_ValueError,
                    "Invalid external batch size or deadline");
    return false;
  }
  try {
    scripts.reserve(PyList_GET_SIZE(records));
    const uint64_t epoch = BKE_mixar_task_access_registry().snapshot().epoch;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(records); ++i) {
      PyObject *row = PyList_GET_ITEM(records, i);
      if (!PyDict_CheckExact(row)) {
        PyErr_SetString(PyExc_TypeError,
                        "Prepared source record must be an exact dict");
        return false;
      }
      PyObject *source = PyDict_GetItemString(row, "source");
      PyObject *filename = PyDict_GetItemString(row, "filename");
      PyObject *bindings = PyDict_GetItemString(row, "bindings");
      PyObject *builtins = PyDict_GetItemString(row, "builtins");
      if (!source || !PyUnicode_CheckExact(source) || !filename ||
          !PyUnicode_CheckExact(filename) || !bindings ||
          !PyDict_CheckExact(bindings) || !builtins ||
          !PyDict_CheckExact(builtins)) {
        PyErr_SetString(PyExc_TypeError, "Incomplete prepared source record");
        return false;
      }
      Py_ssize_t source_size, filename_size;
      const char *source_text = PyUnicode_AsUTF8AndSize(source, &source_size);
      const char *filename_text =
          PyUnicode_AsUTF8AndSize(filename, &filename_size);
      if (!source_text || !filename_text) {
        return false;
      }
      BPYTaskScript script;
      script.source.assign(source_text, source_size);
      script.filename.assign(filename_text, filename_size);
      script.bindings = bindings;
      script.builtins = builtins;
      script.scene = scene;
      script.epoch = epoch;
      script.allow_creation = true;
      if (!declared_roots(row, script)) {
        return false;
      }
      scripts.push_back(std::move(script));
    }
    const auto deadline =
        std::chrono::steady_clock::now() +
        std::chrono::duration_cast<std::chrono::steady_clock::duration>(
            std::chrono::duration<double>(seconds));
    policy = BPYTaskScriptPolicy{nullptr, deadline};
    policy.record_undo = true;
    return true;
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
    return false;
  }
}
