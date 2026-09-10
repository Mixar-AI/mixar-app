/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_object.hh"
#include "bpy_task_script.hh"
#include <array>
#include <optional>

inline constexpr size_t BPY_TASK_MAX_ROOTS = 64;

/** Main owns references through join; workers borrow immutable root records. */
struct BPYTaskRootOwned {
  PyObject *mesh = nullptr, *collection = nullptr, *vertex_type = nullptr;
  blender::mixar::parallel::NativeHandle handle;
  std::unique_ptr<BPYTaskObjectRoot> object;
  ~BPYTaskRootOwned();
};
using BPYTaskRootSet = std::vector<std::unique_ptr<BPYTaskRootOwned>>;
std::unique_ptr<BPYTaskRootOwned>
BPY_task_root_prepare(const BPYTaskScriptRoot &input, uint64_t epoch);
bool BPY_task_roots_prepare(const BPYTaskScript &script, BPYTaskRootSet &roots);

/** No worker-side heap allocation. Explicit reverse teardown is required:
 * std::vector/array element destruction must not choose TLS stack order. */
class BPYTaskRootScopes {
  std::array<std::optional<BPYTaskObjectScope>, BPY_TASK_MAX_ROOTS> objects_;
  std::array<std::optional<BPYTaskMeshTransferScope>, BPY_TASK_MAX_ROOTS>
      meshes_;
  size_t count_ = 0;

public:
  BPYTaskRootScopes() = default;
  void adopt(const BPYTaskRootOwned &root, BPYTaskMainDispatcher &dispatcher,
             uint64_t epoch, BPYTaskNativeCheckpoint checkpoint,
             BPYTaskConflictWait waiting);
  BPYTaskRootScopes(const BPYTaskRootSet &roots,
                    BPYTaskMainDispatcher &dispatcher, uint64_t epoch,
                    BPYTaskNativeCheckpoint checkpoint,
                    BPYTaskConflictWait waiting);
  ~BPYTaskRootScopes();
  BPYTaskRootScopes(const BPYTaskRootScopes &) = delete;
  BPYTaskRootScopes &operator=(const BPYTaskRootScopes &) = delete;
};
