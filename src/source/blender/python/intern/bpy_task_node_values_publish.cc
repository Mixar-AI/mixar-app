/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_node.hh"
#include "bpy_task_material.hh"
#include "bpy_task_admission.hh"
#include "BKE_global.hh"
#include "BKE_main_invariants.hh"
#include "BKE_node_tree_update.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "DNA_node_types.h"

bool BPY_task_node_values_publish(BPYTaskNodes &state, uint64_t owner) {
  BLI_assert(BLI_thread_is_main() && BPY_task_main_access_active());
  bNodeTree *tree = nullptr;
  for (const auto &root : state.roots) {
    if (root->owner->handle.resource != owner || !root->numeric_dirty.load()) { continue; }
    if (!root->valid()) { return false; }
    const auto *parent = root.get();
    while (parent->parent) { parent = parent->parent; }
    tree = static_cast<bNodeTree *>(parent->address);
    BKE_ntree_update_tag_socket_property(tree, static_cast<bNodeSocket *>(root->address));
  }
  if (tree) {
    // Numeric storage changed under the Material lease. Cache dirtiness and
    // global node invariants/notifiers run only at this drained Main boundary.
    BKE_main_ensure_invariants(*G_MAIN, tree->id);
    if (PyErr_Occurred()) { return false; }
    for (const auto &root : state.roots) {
      if (root->owner->handle.resource == owner) { root->numeric_dirty.store(false); }
    }
  }
  return true;
}
