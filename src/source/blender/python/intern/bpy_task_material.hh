/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_mesh_transfer.hh"
#include "bpy_task_node.hh"
#include <memory>
#include <vector>

struct BPYTaskCreation;
struct BPYTaskMaterialRoot {
  PyObject *value = nullptr, *owner = nullptr, *append = nullptr;
  blender::mixar::parallel::NativeHandle handle;
  bool slots = false;
  ~BPYTaskMaterialRoot();
};
/** Main owns all RNA references until join; workers borrow immutable records.
 */
struct BPYTaskMaterials {
  PyObject *collection = nullptr, *create = nullptr, *get = nullptr;
  std::vector<std::unique_ptr<BPYTaskMaterialRoot>> roots;
  std::unique_ptr<BPYTaskNodes> nodes;
  ~BPYTaskMaterials();
  bool prepare(PyObject *data);
  PyObject *bind(PyObject *value, PyObject *mesh = nullptr);
  PyObject *create_material(BPYTaskCreation &creation, PyObject *name);
  PyObject *find(blender::mixar::parallel::NativeHandle handle) const;
};
class BPYTaskMaterialScope {
  BPYTaskMaterialScope *previous_;

public:
  BPYTaskCreation &creation;
  BPYTaskMainDispatcher &dispatcher;
  BPYTaskConflictWait waiting;
  std::array<const BPYTaskMaterialRoot *, 128> adopted{};
  size_t count = 0;
  std::array<const BPYTaskNodeRoot *, 512> node_adopted{};
  size_t node_count = 0;
  BPYTaskMaterialScope(BPYTaskCreation &, BPYTaskMainDispatcher &,
                       BPYTaskConflictWait);
  ~BPYTaskMaterialScope();
  BPYTaskMaterialScope(const BPYTaskMaterialScope &) = delete;
  BPYTaskMaterialScope &operator=(const BPYTaskMaterialScope &) = delete;
  PyObject *adopt(PyObject *capsule);
  const BPYTaskMaterialRoot *find(PyObject *value) const;
};
BPYTaskMaterialScope *BPY_task_material_scope();
bool BPY_task_material_matches(PyObject *);
bool BPY_task_material_callable(PyObject *);
PyObject *BPY_task_material_data();
PyObject *BPY_task_material_slots(PyObject *mesh);
PyObject *BPY_task_material_getattro(PyObject *, PyObject *);
int BPY_task_material_setattro(PyObject *, PyObject *, PyObject *);
PyObject *BPY_task_material_call(PyObject *, PyObject *const *, size_t,
                                 PyObject *);
PyObject *BPY_task_material_item(PyObject *, PyObject *);
PyObject *BPY_task_material_get(PyObject *, PyObject *);
Py_ssize_t BPY_task_material_length(PyObject *);
/** Detached native access. Values are owned snapshots; no borrowed RNA array.
 */
PyObject *BPY_task_material_values(const BPYTaskMaterialRoot &, const char *,
                                   PyObject *, uint64_t, BPYTaskConflictWait);
