/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_node.hh"
#include "bpy_task_material.hh"
#include "bpy_task_admission.hh"
#include "bpy_rna.hh"
#include "BPY_extern.hh"
#include "BKE_global.hh"
#include "BKE_main_invariants.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "DNA_node_types.h"
#include "MEM_guardedalloc.h"
#include "WM_api.hh"
#include "WM_types.hh"

bool BPY_task_node_links_drain(BPYTaskNodes &state) {
  BLI_assert(BLI_thread_is_main());
  BLI_assert(!BPY_task_batch_active() || BPY_task_main_access_active());
  bool ok = true;
  PyObject *error = nullptr;
  for (size_t i = 0; i < state.retired_link_count; ++i) {
    auto &entry = state.retired_links[i];
    // Owner deletion already invalidates its wrappers. Never dereference the
    // saved owner address; it is only a weakref-registry key.
    if (BKE_mixar_task_access_registry().contains_handle(entry.tree->owner->handle) &&
        !BPY_rna_invalidate_address(entry.rna_owner, entry.link)) {
      ok = false;
      auto *raised = PyErr_GetRaisedException();
      if (!error) { error = raised; } else { Py_XDECREF(raised); }
      // Allocation failure cannot leave aliases pointing at freed storage.
      // Exceptional fallback invalidates the whole tree's wrappers without
      // allocation and reports publication failure; the graph data survives.
      BPYTaskRNAInvalidationScope invalidating;
      BPY_id_release(entry.rna_owner);
    }
    MEM_freeN(entry.link);
    entry = {};
    ++state.activity->freed_links;
  }
  state.retired_link_count = 0;
  if (error) { PyErr_SetRaisedException(error); }
  return ok;
}

bool BPY_task_node_links_publish(BPYTaskNodes &state, uint64_t owner) {
  BLI_assert(BLI_thread_is_main() && BPY_task_main_access_active());
  for (const auto &root : state.roots) {
    if (root->view != BPYTaskNodeView::Tree || root->owner->handle.resource != owner ||
        !root->graph_dirty.load()) { continue; }
    if (!root->valid()) { return false; }
    auto *tree = static_cast<bNodeTree *>(root->address);
    BKE_main_ensure_invariants(*G_MAIN, tree->id);
    if (PyErr_Occurred() || !root->valid()) { return false; }
    WM_main_add_notifier(NC_NODE | NA_EDITED, tree);
    root->graph_dirty.store(false);
  }
  return true;
}
