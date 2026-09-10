/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_roots.hh"
#include "bpy_task_material.hh"
#include <optional>
struct ID;

/** Main owns all references and dynamic roots through worker join. Canonical
 * lookup refs are immutable after preparation. Only Main changes the ledger;
 * workers receive a completed root through a synchronized dispatcher result. */
struct BPYTaskCreation {
  PyObject *data = nullptr, *scene = nullptr, *meshes = nullptr,
           *objects = nullptr;
  PyObject *master = nullptr, *links = nullptr;
  PyObject *new_mesh = nullptr, *new_object = nullptr, *link = nullptr;
  blender::mixar::parallel::NativeHandle scene_handle;
  uint64_t epoch = 0;
  size_t capacity = 0;
  BPYTaskRootSet roots;
  std::unique_ptr<BPYTaskMaterials> materials;
  struct Created {
    unsigned session_uid;
    PyObject *value; // Retained wrapper, never the authority for ID lifetime.
  };
  std::vector<Created> created;
  std::vector<unsigned>
      native_created; // Stable session IDs, never raw pointers.
  size_t published_created = 0, published_native = 0;
  ID *resolve(unsigned session_uid) const;
  PyObject *operator_call = nullptr;
  PyObject *primitive(const char *name, PyObject *kwargs);
  PyObject *copy(PyObject *source, PyObject *expected_mesh, bool object);
  ~BPYTaskCreation();
  bool prepare(PyObject *scene, uint64_t epoch, size_t initial_roots);
  PyObject *create(bool object, PyObject *name, PyObject *mesh,
                   blender::mixar::parallel::NativeHandle mesh_handle);
  // Validate every ID; optionally tag only entries added since the last frame.
  bool publish(bool incremental = false);
  PyObject *receipt(bool removed = false) const;
};

class BPYTaskCreationScope {
  friend bool BPY_task_creation_matches(PyObject *);
  friend PyObject *BPY_task_primitive_call(const char *, PyObject *);
  friend PyObject *BPY_task_id_copy(PyObject *, PyObject *, bool);
  friend PyObject *BPY_task_creation_getattro(PyObject *, PyObject *);
  friend bool BPY_task_creation_callable(PyObject *);
  friend PyObject *BPY_task_creation_call(PyObject *, PyObject *const *, size_t,
                                          PyObject *);
  BPYTaskCreation *state_;
  BPYTaskMainDispatcher &dispatcher_;
  BPYTaskConflictWait waiting_;
  BPYTaskNativeCheckpoint checkpoint_;
  BPYTaskRootScopes roots_;
  std::optional<BPYTaskMaterialScope> materials_;
  BPYTaskCreationScope *previous_;

public:
  BPYTaskCreationScope(BPYTaskCreation *state,
                       BPYTaskMainDispatcher &dispatcher,
                       BPYTaskConflictWait waiting,
                       BPYTaskNativeCheckpoint checkpoint);
  ~BPYTaskCreationScope();
  BPYTaskCreationScope(const BPYTaskCreationScope &) = delete;
  BPYTaskCreationScope &operator=(const BPYTaskCreationScope &) = delete;
};
bool BPY_task_creation_matches(PyObject *self);
PyObject *BPY_task_creation_getattro(PyObject *self, PyObject *name);
bool BPY_task_creation_callable(PyObject *self);
PyObject *BPY_task_creation_call(PyObject *self, PyObject *const *args,
                                 size_t nargsf, PyObject *kwnames);

PyObject *BPY_task_primitive_call(const char *name, PyObject *kwargs);
PyObject *BPY_task_id_copy(PyObject *source, PyObject *token, bool object);
PyObject *bpy_mixar_task_operator_call(PyObject *, PyObject *args);
