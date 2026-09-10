/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Controlled background diagnostic. Workers execute native mesh operations,
 * never Python. The main thread retains the GIL and does not pump UI events. */
#include <Python.h>

#include <atomic>
#include <chrono>
#include <cstring>
#include <ctime>
#include <exception>
#include <set>
#include <thread>
#include <vector>

#include "../bpy_rna.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_mesh.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_mixar_task_mesh.hh"
#include "BLI_threads.h"
#include "DEG_depsgraph.hh"
#include "DNA_ID.h"
#include "DNA_mesh_types.h"

PyObject *bpy_mixar_task_mesh_probe(PyObject *, PyObject *args) {
  using namespace blender::mixar::parallel;
  if (!BLI_thread_is_main() || !G.background) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Native mesh diagnostic requires background main thread");
    return nullptr;
  }
  PyObject *input;
  int iterations, transform = 0;
  if (!PyArg_ParseTuple(args, "Oi|p:_mixar_task_mesh_probe", &input,
                        &iterations, &transform)) {
    return nullptr;
  }
  PyObject *sequence = PySequence_Tuple(input);
  if (!sequence) {
    return nullptr;
  }
  if (PyTuple_GET_SIZE(sequence) != 10 || iterations < 1 || iterations > 1000) {
    Py_DECREF(sequence);
    PyErr_SetString(PyExc_ValueError,
                    "Expected ten test meshes and 1..1000 iterations");
    return nullptr;
  }
  std::vector<NativeHandle> handles;
  std::vector<ID *> owners;
  std::set<const void *> initial_buffers;
  for (int i = 0; i < 10; ++i) {
    PyObject *item = PyTuple_GET_ITEM(sequence, i);
    if (!BPy_StructRNA_Check(item) ||
        pyrna_struct_validity_check(reinterpret_cast<BPy_StructRNA *>(item)) <
            0) {
      Py_DECREF(sequence);
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_TypeError, "Expected RNA test mesh");
      }
      return nullptr;
    }
    auto *wrapper = reinterpret_cast<BPy_StructRNA *>(item);
    ID *id = wrapper->ptr->owner_id;
    if (!id || wrapper->ptr->data != id || GS(id->name) != ID_ME ||
        std::strncmp(id->name + 2, "__mixar_mesh_probe_", 19) != 0 ||
        BKE_libblock_find_session_uid(G_MAIN, id->session_uid) != id) {
      Py_DECREF(sequence);
      PyErr_SetString(PyExc_ValueError,
                      "Only named diagnostic meshes in Main qualify");
      return nullptr;
    }
    const auto handle = BKE_mixar_task_publish(*id);
    if (!handle) {
      Py_DECREF(sequence);
      PyErr_SetString(PyExc_RuntimeError,
                      "Could not publish native mesh handle");
      return nullptr;
    }
    handles.push_back(handle);
    owners.push_back(id);
    initial_buffers.insert(
        reinterpret_cast<Mesh *>(id)->vert_positions().data());
  }
  const uint64_t epoch = BKE_mixar_task_access_registry().snapshot().epoch;
  std::atomic<bool> start = false, cancel = false;
  std::atomic<int> ready = 0;
  std::vector<int> completed(10, 0), conflicts(10, 0);
  std::vector<size_t> thread_ids(10, 0);
  std::vector<std::thread> workers;
  auto join = [&] {
    for (auto &worker : workers) {
      worker.join();
    }
  };
  try {
    for (int i = 0; i < 10; ++i) {
      workers.emplace_back([&, i] {
        thread_ids[i] =
            std::hash<std::thread::id>{}(std::this_thread::get_id());
        ++ready;
        while (!start && !cancel) {
          std::this_thread::yield();
        }
        const auto deadline =
            std::chrono::steady_clock::now() + std::chrono::seconds(30);
        const blender::float3 delta(float(i + 1) / 1024.0f, 0.0f, 0.0f);
        while (completed[i] != iterations && !cancel) {
          if (std::chrono::steady_clock::now() > deadline) {
            cancel = true;
            break;
          }
          MixarMeshMutationResult result;
          try {
            if (transform) {
              auto matrix = blender::float4x4::identity();
              matrix.location() = delta;
              result = BKE_mixar_task_mesh_transform(handles[i], epoch, matrix);
            } else {
              result = BKE_mixar_task_mesh_translate(handles[i], epoch, delta);
            }
          } catch (...) {
            cancel = true;
            break;
          }
          if (result.admission == NativeAdmissionStatus::Conflict) {
            ++conflicts[i];
            std::this_thread::yield();
            continue;
          }
          if (result.admission != NativeAdmissionStatus::Granted ||
              !result.valid_mesh) {
            cancel = true;
            break;
          }
          ++completed[i];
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
  while (ready != 10) {
    std::this_thread::yield();
  }
  const auto wall_begin = std::chrono::steady_clock::now();
  const std::clock_t cpu_begin = std::clock();
  start = true;
  join();
  const double cpu = double(std::clock() - cpu_begin) / CLOCKS_PER_SEC;
  const double wall = std::chrono::duration<double>(
                          std::chrono::steady_clock::now() - wall_begin)
                          .count();
  /* Include partial mutations in depsgraph notification before any error path.
   * All native leases and pins have ended before the main thread does this. */
  for (ID *owner : owners) {
    DEG_id_tag_update(owner, ID_RECALC_GEOMETRY);
  }
  if (cancel) {
    Py_DECREF(sequence);
    PyErr_SetString(PyExc_RuntimeError,
                    "Native mesh diagnostic failed; partial changes remain");
    return nullptr;
  }
  PyObject *rows = PyList_New(0);
  if (!rows) {
    Py_DECREF(sequence);
    return nullptr;
  }
  for (int i = 0; i < 10; ++i) {
    PyObject *row =
        Py_BuildValue("{s:K,s:i,s:i}", "thread_id",
                      static_cast<unsigned long long>(thread_ids[i]),
                      "completed", completed[i], "conflicts", conflicts[i]);
    if (!row || PyList_Append(rows, row) < 0) {
      Py_XDECREF(row);
      Py_DECREF(rows);
      Py_DECREF(sequence);
      return nullptr;
    }
    Py_DECREF(row);
  }
  Py_DECREF(sequence);
  return Py_BuildValue("{s:s,s:O,s:d,s:d,s:d,s:i,s:N}", "scope",
                       "native_mesh_writes_not_parallel_bpy",
                       "matrix_transform", transform ? Py_True : Py_False,
                       "cpu_seconds", cpu, "wall_seconds", wall,
                       "cpu_over_wall", cpu / wall, "initial_position_buffers",
                       int(initial_buffers.size()), "workers", rows);
}
