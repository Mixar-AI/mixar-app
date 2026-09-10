/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLI_mixar_native_access.hh"
#include <Python.h>
#include <array>
#include <atomic>

struct BPy_PropertyRNA;
struct BPy_StructRNA;
class BPYTaskMainDispatcher;

/** Native dispatcher checkpoint after Python detachment and before any pin.
 * Must not call Python. False cancels before native access. Diagnostics use
 * this boundary to prove that all Python workers can detach together. */
struct BPYTaskNativeCheckpoint {
  bool (*before_access)(void *) = nullptr;
  void *data = nullptr;
};

/** Optional bounded retry for an operation refused BEFORE mutation. The caller
 * owns cancellation/statistics storage until all workers join. A worker owns
 * its own conflict counter. No arbitrary script or partial operation is
 * replayed. */
struct BPYTaskConflictWait {
  bool enabled = false;
  std::chrono::steady_clock::time_point deadline;
  const std::atomic<bool> *cancelled = nullptr;
  uint64_t *conflicts = nullptr;
};

/** Borrowed dispatch metadata for the active worker scope. The caller retains
 * its Mesh argument and must not keep this descriptor beyond that scope. */
struct BPYTaskMeshDispatchTarget {
  BPYTaskMainDispatcher *dispatcher;
  blender::mixar::parallel::NativeHandle handle;
  uint64_t epoch;
  BPYTaskConflictWait waiting;
};
bool BPY_task_mesh_dispatch_target(PyObject *mesh,
                                   BPYTaskMeshDispatchTarget &target);

/** Routes only the retained mesh-vertices collection on a controlled worker.
 * This does not admit any other concurrent bpy access. Enter/exit attached. */
class BPYTaskMeshTransferScope {
  friend bool BPY_task_mesh_dispatch_target(PyObject *,
                                            BPYTaskMeshDispatchTarget &);
  friend PyObject *BPY_task_mesh_collection_transfer(BPy_PropertyRNA *,
                                                     PyObject *, bool);
  friend PyObject *BPY_task_mesh_struct_getattro(BPy_StructRNA *, PyObject *);
  friend PyObject *BPY_task_mesh_collection_getattro(BPy_PropertyRNA *,
                                                     PyObject *);
  friend Py_ssize_t BPY_task_mesh_collection_length(BPy_PropertyRNA *);
  friend PyObject *BPY_task_mesh_function_call(PyObject *, PyObject *const *,
                                               size_t, PyObject *);
  friend PyObject *BPY_task_mesh_collection_item(BPy_PropertyRNA *, Py_ssize_t);
  friend bool BPY_task_mesh_vertex_target(PyObject *, PyObject *,
                                          BPYTaskMeshDispatchTarget &);
  friend PyObject *BPY_task_mesh_collection_iter(BPy_PropertyRNA *);
  friend bool BPY_task_mesh_collection_owned(BPy_PropertyRNA *);
  PyObject *vertex_type_;
  BPy_StructRNA *mesh_;
  BPy_PropertyRNA *collection_;
  blender::mixar::parallel::NativeHandle handle_;
  uint64_t epoch_;
  BPYTaskNativeCheckpoint checkpoint_;
  BPYTaskConflictWait waiting_;
  BPYTaskMainDispatcher *dispatcher_;
  PyObject *vertex_add_ = nullptr;
  PyObject *mesh_transform_ = nullptr;
  BPYTaskMeshTransferScope *previous_;
  static BPYTaskMeshTransferScope *for_mesh(PyObject *);
  static BPYTaskMeshTransferScope *for_collection(PyObject *);
  static BPYTaskMeshTransferScope *for_callable(PyObject *);

public:
  BPYTaskMeshTransferScope(BPy_StructRNA *mesh, BPy_PropertyRNA *collection,
                           blender::mixar::parallel::NativeHandle handle,
                           uint64_t epoch, BPYTaskNativeCheckpoint checkpoint,
                           BPYTaskConflictWait waiting = {},
                           BPYTaskMainDispatcher *dispatcher = nullptr,
                           PyObject *vertex_type = nullptr);
  ~BPYTaskMeshTransferScope();
  BPYTaskMeshTransferScope(const BPYTaskMeshTransferScope &) = delete;
  BPYTaskMeshTransferScope &
  operator=(const BPYTaskMeshTransferScope &) = delete;
};
bool BPY_task_mesh_transfer_active();
PyObject *BPY_task_mesh_struct_getattro(BPy_StructRNA *self, PyObject *name);
PyObject *BPY_task_mesh_collection_getattro(BPy_PropertyRNA *self,
                                            PyObject *name);
Py_ssize_t BPY_task_mesh_collection_length(BPy_PropertyRNA *self);
PyObject *BPY_task_mesh_function_call(PyObject *callable, PyObject *const *args,
                                      size_t nargsf, PyObject *kwnames);
PyObject *BPY_task_mesh_collection_transfer(BPy_PropertyRNA *self,
                                            PyObject *args, bool set);

/** Internal bindings, not exposed as public bpy methods. Caller must establish
 * an execution epoch excluding unaudited native/RNA/UI access. Both functions
 * enter attached and return attached. No Python storage aliases native work. */
PyObject *
BPY_task_mesh_positions_set(blender::mixar::parallel::NativeHandle handle,
                            uint64_t epoch, PyObject *input,
                            BPYTaskNativeCheckpoint checkpoint = {},
                            BPYTaskConflictWait waiting = {});
/** Returns an immutable bytes snapshot of native float32 XYZ coordinates. */
PyObject *
BPY_task_mesh_positions_get(blender::mixar::parallel::NativeHandle handle,
                            uint64_t epoch, Py_ssize_t count,
                            BPYTaskNativeCheckpoint checkpoint = {},
                            BPYTaskConflictWait waiting = {});

PyObject *BPY_task_mesh_transform(blender::mixar::parallel::NativeHandle handle,
                                  uint64_t epoch,
                                  const std::array<float, 16> &matrix,
                                  BPYTaskConflictWait waiting);
PyObject *
BPY_task_mesh_transform_call(PyObject *const *args, size_t nargsf,
                             PyObject *kwnames,
                             blender::mixar::parallel::NativeHandle handle,
                             uint64_t epoch, BPYTaskConflictWait waiting);
