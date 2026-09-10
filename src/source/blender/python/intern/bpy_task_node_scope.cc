/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_node_internal.hh"
#include "bpy_task_creation.hh"
#include "bpy_task_context_dispatch.hh"
#include "bpy_rna.hh"
#include "DNA_ID.h"
#include "DNA_material_types.h"
#include "DNA_node_types.h"
#include "BKE_node.hh"
#include "BLI_listbase.h"
#include "RNA_prototypes.hh"
#include <cstring>

const BPYTaskNodeRoot *BPY_task_node_find(PyObject *value) {
  const auto *scope = BPY_task_material_scope();
  if (scope) {
    for (size_t i = 0; i < scope->node_count; ++i) {
      if (scope->node_adopted[i]->value == value) { return scope->node_adopted[i]; }
    }
  }
  return nullptr;
}
bool BPY_task_node_matches(PyObject *value) {
  const auto *root = BPY_task_node_find(value);
  return root && root->view != BPYTaskNodeView::Method;
}
bool BPY_task_node_callable(PyObject *value) {
  const auto *root = BPY_task_node_find(value);
  return root && root->view == BPYTaskNodeView::Method;
}
PyObject *BPY_task_node_adopt(PyObject *result) {
  if (!result || !PyCapsule_IsValid(result, "mixar.task.node_root")) { return result; }
  auto *root = static_cast<BPYTaskNodeRoot *>(PyCapsule_GetPointer(result, "mixar.task.node_root"));
  auto &scope = *BPY_task_material_scope();
  if (!BPY_task_node_find(root->value)) {
    if (scope.node_count == scope.node_adopted.size()) {
      Py_DECREF(result);
      PyErr_SetString(PyExc_RuntimeError, "Task node adoption limit reached");
      return nullptr;
    }
    scope.node_adopted[scope.node_count++] = root;
  }
  Py_DECREF(result);
  return Py_NewRef(root->value);
}
PyObject *BPY_task_node_dispatch_impl(const BPYTaskMaterialRoot &owner,
                                std::function<PyObject *()> action,
                                std::initializer_list<PyObject *> keepalive, bool writing) {
  auto &scope = *BPY_task_material_scope();
  return BPY_task_node_adopt(BPY_task_context_dispatch(
      scope.dispatcher, scope.creation.epoch, owner.handle,
      [&owner, writing, action = std::move(action)] {
        // The dispatcher's owner/epoch barrier runs before this RNA access.
        const PointerRNA *ptr = pyrna_struct_as_ptr(owner.owner, &RNA_Material);
        if (!ptr) { return static_cast<PyObject *>(nullptr); }
        if (writing && (ptr->owner_id->lib || ptr->owner_id->override_library)) {
          PyErr_SetString(PyExc_RuntimeError, "Task node edits require an editable local Material");
          return static_cast<PyObject *>(nullptr);
        }
        auto *tree = static_cast<Material *>(ptr->data)->nodetree;
        if (tree) {
          LISTBASE_FOREACH (bNode *, node, &tree->nodes) {
            if (!node->typeinfo || node->typeinfo->rna_ext.data ||
                node->typeinfo->rna_ext.call || node->typeinfo->initfunc_api ||
                node->typeinfo->freefunc_api || node->typeinfo->copyfunc_api) {
              PyErr_SetString(PyExc_RuntimeError, "Task node graphs do not admit registered Python node callbacks");
              return static_cast<PyObject *>(nullptr);
            }
          }
        }
        return action();
      }, keepalive, scope.waiting.deadline, scope.waiting.cancelled,
      writing ? blender::mixar::parallel::ShadingChange : 0));
}
PyObject *BPY_task_node_bind_result(BPYTaskNodes &state, PyObject *value, BPYTaskNodeView view,
                                  const BPYTaskMaterialRoot &owner,
                                  const BPYTaskNodeRoot *parent, const char *method) {
  if (!value) { return nullptr; }
  PyObject *result = nullptr;
  try { result = state.bind(value, view, owner, parent, method); }
  catch (const std::bad_alloc &) { PyErr_NoMemory(); }
  PyObject *error = PyErr_GetRaisedException();
  Py_DECREF(value);
  PyErr_SetRaisedException(error);
  return result;
}
