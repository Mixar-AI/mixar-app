/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_mesh_transfer.hh"
#include <memory>

/** Prepared on Main, retained until all script workers join. */
struct BPYTaskObjectRoot {
  PyObject *object = nullptr, *mesh = nullptr;
  PyObject *view_type = nullptr;
  unsigned char view_callback = 0;
  blender::mixar::parallel::NativeHandle handle;
  uint64_t epoch;
  ~BPYTaskObjectRoot();
};
std::unique_ptr<BPYTaskObjectRoot>
BPY_task_object_prepare(PyObject *object, PyObject *mesh,
                        blender::mixar::parallel::NativeHandle mesh_handle,
                        uint64_t epoch);

/** Scope borrows a prepared root. The runner retains it through worker join. */
class BPYTaskObjectScope {
  friend bool BPY_task_object_view_target(PyObject *, PyObject *,
                                          struct BPYTaskObjectViewTarget &);
  friend bool BPY_task_object_matches(PyObject *);
  friend PyObject *BPY_task_object_getattro(PyObject *, PyObject *);
  friend int BPY_task_object_setattro(PyObject *, PyObject *, PyObject *);
  const BPYTaskObjectRoot *root_;
  BPYTaskMainDispatcher &dispatcher_;
  BPYTaskConflictWait waiting_;
  BPYTaskObjectScope *previous_;
  static BPYTaskObjectScope *find(PyObject *object);

public:
  BPYTaskObjectScope(const BPYTaskObjectRoot *root,
                     BPYTaskMainDispatcher &dispatcher,
                     BPYTaskConflictWait waiting);
  ~BPYTaskObjectScope();
  BPYTaskObjectScope(const BPYTaskObjectScope &) = delete;
  BPYTaskObjectScope &operator=(const BPYTaskObjectScope &) = delete;
};
/** Identity-only admission; no RNA/native pointer read. */
bool BPY_task_object_matches(PyObject *self);
PyObject *BPY_task_object_getattro(PyObject *self, PyObject *name);
int BPY_task_object_setattro(PyObject *self, PyObject *name, PyObject *value);

struct BPYTaskObjectViewTarget {
  const BPYTaskObjectRoot *root;
  BPYTaskMainDispatcher *dispatcher;
  BPYTaskConflictWait waiting;
};
/** Type identity is a per-prepared-root token. This never dereferences RNA. */
bool BPY_task_object_view_target(PyObject *object, PyObject *type,
                                 BPYTaskObjectViewTarget &target);
