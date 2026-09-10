/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Experimental-build diagnostic. No worker in this probe calls Python/bpy. */
#include <Python.h>

#include <atomic>
#include <chrono>
#include <cstring>
#include <exception>
#include <string>
#include <thread>
#include <vector>

#include "../bpy_rna.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_set.hh"
#include "BLI_threads.h"
#include "DNA_ID.h"

PyObject *bpy_mixar_task_lifetime_probe(PyObject *, PyObject *objects) {
  using namespace blender::mixar::parallel;
  auto &domain = BKE_mixar_task_lifetime_domain();
  auto &registry = BKE_mixar_task_access_registry();
  const uint64_t epoch = registry.snapshot().epoch;
  if (!BLI_thread_is_main() || domain.snapshot().retirements != 0) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Lifetime probe needs the idle main thread");
    return nullptr;
  }
  PyObject *sequence = PySequence_Tuple(objects);
  if (!sequence) {
    return nullptr;
  }
  const Py_ssize_t count = PyTuple_GET_SIZE(sequence);
  if (count != 10) {
    Py_DECREF(sequence);
    PyErr_SetString(PyExc_ValueError,
                    "Lifetime probe requires exactly ten objects");
    return nullptr;
  }
  std::vector<NativeHandle> handles;
  std::vector<std::string> names;
  std::vector<int> tags;
  std::vector<int> users;
  blender::Set<ID *> to_delete;
  for (Py_ssize_t i = 0; i < count; ++i) {
    PyObject *item = PyTuple_GET_ITEM(sequence, i);
    if (!BPy_StructRNA_Check(item)) {
      Py_DECREF(sequence);
      PyErr_SetString(PyExc_TypeError, "Expected RNA test objects");
      return nullptr;
    }
    auto *wrapper = reinterpret_cast<BPy_StructRNA *>(item);
    if (pyrna_struct_validity_check(wrapper) < 0) {
      Py_DECREF(sequence);
      return nullptr;
    }
    ID *id = wrapper->ptr->owner_id;
    if (!id || wrapper->ptr->data != id || GS(id->name) != ID_OB ||
        std::strncmp(id->name + 2, "__mixar_lifetime_probe_", 23) != 0 ||
        BKE_libblock_find_session_uid(G_MAIN, id->session_uid) != id ||
        to_delete.contains(id)) {
      Py_DECREF(sequence);
      PyErr_SetString(
          PyExc_ValueError,
          "Only distinct named lifetime-test objects in Main qualify");
      return nullptr;
    }
    const auto handle = BKE_mixar_task_publish(*id);
    if (!handle) {
      Py_DECREF(sequence);
      PyErr_SetString(PyExc_RuntimeError, "Could not publish native ID handle");
      return nullptr;
    }
    handles.push_back(handle);
    names.emplace_back(id->name);
    tags.push_back(id->tag);
    users.push_back(id->us);
    to_delete.add(id);
  }

  std::atomic<int> ready = 0;
  std::atomic<bool> cancel = false;
  std::vector<int> results(count, 0);
  std::vector<std::thread> workers;
  auto join = [&] {
    for (auto &worker : workers) {
      worker.join();
    }
  };
  try {
    for (int i = 0; i < count; ++i) {
      workers.emplace_back([&, i] {
        NativeAccess access(registry, epoch,
                            {{handles[i].resource, AccessMode::Read}});
        if (!access) {
          results[i] = -1;
          ++ready;
          return;
        }
        const ID *id = static_cast<const ID *>(access.read(handles[i]));
        ++ready;
        const auto deadline =
            std::chrono::steady_clock::now() + std::chrono::seconds(10);
        while (domain.snapshot().retirements == 0 && !cancel.load()) {
          if (std::chrono::steady_clock::now() >= deadline) {
            results[i] = -2;
            return;
          }
          std::this_thread::yield();
        }
        if (!cancel.load()) {
          /* Read actual shared-Main memory AFTER deletion has requested entry.
           * The retirement boundary must keep it untouched until this pin ends.
           */
          results[i] = (id && std::strcmp(id->name, names[i].c_str()) == 0 &&
                        id->tag == tags[i] && id->us == users[i])
                           ? 1
                           : -3;
        }
      });
    }
  } catch (const std::exception &error) {
    cancel = true;
    join();
    Py_DECREF(sequence);
    PyErr_SetString(PyExc_RuntimeError, error.what());
    return nullptr;
  }
  const auto deadline =
      std::chrono::steady_clock::now() + std::chrono::seconds(10);
  while (ready.load() != count && std::chrono::steady_clock::now() < deadline) {
    std::this_thread::yield();
  }
  const auto pins = domain.snapshot().pins;
  if (ready.load() != count || pins != size_t(count)) {
    cancel = true;
    join();
    Py_DECREF(sequence);
    PyErr_SetString(PyExc_RuntimeError,
                    "Lifetime probe failed to acquire ten native pins");
    return nullptr;
  }
  const size_t deleted = BKE_id_multi_delete(G_MAIN, to_delete);
  join();
  Py_DECREF(sequence);
  for (const int result : results) {
    if (result != 1) {
      PyErr_Format(PyExc_RuntimeError, "Native lifetime reader failed: %d",
                   result);
      return nullptr;
    }
  }
  for (const auto handle : handles) {
    NativeAccess stale(registry, epoch, {{handle.resource, AccessMode::Read}});
    if (stale.status() != NativeAdmissionStatus::StaleHandle ||
        stale.read(handle)) {
      PyErr_SetString(PyExc_RuntimeError,
                      "Deleted native handle remained resolvable");
      return nullptr;
    }
  }
  return Py_BuildValue("{s:s,s:i,s:i,s:i,s:i}", "scope",
                       "native_main_retirement_not_parallel_bpy", "workers",
                       int(count), "pins_before_delete", int(pins), "deleted",
                       int(deleted), "stale_native_handles_rejected",
                       int(count));
}
