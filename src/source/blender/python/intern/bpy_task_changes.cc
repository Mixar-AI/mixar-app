/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_changes.hh"
#include "BKE_global.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DNA_ID.h"
#include "RNA_prototypes.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "bpy_rna.hh"
#include "bpy_task_creation.hh"

namespace {
using namespace blender::mixar::parallel;
PyObject *find(NativeHandle handle, const BPYTaskRootSet &roots) {
  for (const auto &root : roots) {
    if (root->handle.resource == handle.resource) {
      return root->mesh;
    }
    if (root->object && root->object->handle.resource == handle.resource) {
      return root->object->object;
    }
  }
  return nullptr;
}
bool tag(const TaskChangeJournal::Snapshot &snapshot,
         const BPYTaskRootSet &roots, const BPYTaskCreation *creation,
         std::array<PyObject *, 256> &owners) {
  BLI_assert(BLI_thread_is_main());
  BLI_assert(!BKE_mixar_task_lifetime_domain().current_thread_pinned());
  bool invalid = snapshot.overflow;
  // No journal lock crosses RNA/DEG calls. Root references are still
  // Main-owned. Continue tagging other entries even if one has become invalid.
  for (size_t i = 0; i < snapshot.size; ++i) {
    const auto &entry = snapshot.entries[i];
    auto *value = find(entry.handle, roots);
    if (!value && creation) {
      value = entry.handle.resource == creation->scene_handle.resource
                  ? creation->scene
                  : find(entry.handle, creation->roots);
      if (!value && creation->materials) {
        value = creation->materials->find(entry.handle);
      }
    }
    const PointerRNA *ptr =
        value ? pyrna_struct_as_ptr(value, &RNA_ID) : nullptr;
    if (!ptr ||
        !BKE_mixar_task_access_registry().contains_handle(entry.handle)) {
      invalid = true;
      PyErr_Clear();
      continue;
    }
    owners[i] = value;
    if (entry.flags & NodeGraphChange) {
      if (!creation || !creation->materials ||
          !BPY_task_node_links_publish(*creation->materials->nodes, entry.handle.resource) ||
          !BKE_mixar_task_access_registry().contains_handle(entry.handle) ||
          !(ptr = pyrna_struct_as_ptr(value, &RNA_ID))) {
        invalid = true;
        PyErr_Clear();
        continue;
      }
    }
    if (entry.flags & NodeValueChange) {
      if (!creation || !creation->materials ||
          !BPY_task_node_values_publish(*creation->materials->nodes, entry.handle.resource) ||
          !BKE_mixar_task_access_registry().contains_handle(entry.handle) ||
          !(ptr = pyrna_struct_as_ptr(value, &RNA_ID))) {
        invalid = true;
        PyErr_Clear();
        continue;
      }
    }
    int flags = 0;
    if (entry.flags & GeometryChange) {
      flags |= ID_RECALC_GEOMETRY;
    }
    if (entry.flags & TransformChange) {
      flags |= ID_RECALC_TRANSFORM;
    }
    if (entry.flags & ShadingChange) {
      // RNA's property callback tags shading, but rna_property_update also
      // synchronizes the evaluated copy and parameters. Native writes bypass
      // both layers; omitting this leaves Workbench reading the previous color.
      flags |=
          ID_RECALC_SHADING | ID_RECALC_SYNC_TO_EVAL | ID_RECALC_PARAMETERS;
      WM_main_add_notifier(NC_MATERIAL | ND_SHADING, ptr->owner_id);
      WM_main_add_notifier(NC_MATERIAL | ND_SHADING_DRAW, ptr->owner_id);
    }
    if (flags) {
      DEG_id_tag_update(ptr->owner_id, flags);
    }
    if (entry.flags & RelationsChange) {
      DEG_relations_tag_update(G_MAIN);
    }
  }
  if (invalid) {
    PyErr_SetString(
        PyExc_RuntimeError,
        "Task change publication has an incomplete or invalid journal");
    return false;
  }
  return true;
}
} // namespace

bool BPY_task_changes_publish_frame(TaskChangeJournal &journal,
                                    const BPYTaskRootSet &roots,
                                    const BPYTaskCreation *creation,
                                    uint64_t &cursor) {
  const auto snapshot = journal.snapshot(cursor);
  std::array<PyObject *, 256> owners{};
  if (!tag(snapshot, roots, creation, owners)) {
    return false;
  }
  cursor = snapshot.revision;
  return true;
}

PyObject *BPY_task_changes_publish(TaskChangeJournal &journal,
                                   const BPYTaskRootSet &roots,
                                   const BPYTaskCreation *creation) {
  const auto snapshot = journal.snapshot();
  std::array<PyObject *, 256> owners{};
  if (!tag(snapshot, roots, creation, owners)) {
    return nullptr;
  }
  PyObject *result = PyTuple_New(snapshot.size);
  for (size_t i = 0; result && i < snapshot.size; ++i) {
    const unsigned flags = snapshot.entries[i].flags;
    PyObject *row =
        Py_BuildValue("{s:O,s:O,s:O,s:O,s:O}", "id", owners[i], "geometry",
                      flags & GeometryChange ? Py_True : Py_False, "transform",
                      flags & TransformChange ? Py_True : Py_False, "relations",
                      flags & RelationsChange ? Py_True : Py_False, "shading",
                      flags & ShadingChange ? Py_True : Py_False);
    if (!row) {
      Py_CLEAR(result);
      break;
    }
    PyTuple_SET_ITEM(result, i, row);
  }
  return result;
}
