/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_node.hh"
#include "bpy_task_material.hh"
#include "bpy_rna.hh"
#include "BKE_mixar_node_lifetime.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_node.hh"
#include "BLI_listbase.h"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "DNA_material_types.h"
#include "DNA_node_types.h"
#include "RNA_prototypes.hh"
#include "RNA_access.hh"
#include <cstring>

using namespace blender::mixar::parallel;
namespace {
NodeElementKind kind(BPYTaskNodeView view) {
  switch (view) {
    case BPYTaskNodeView::Node: return NodeElementKind::Node;
    case BPYTaskNodeView::Socket: return NodeElementKind::Socket;
    case BPYTaskNodeView::Link: return NodeElementKind::Link;
    default: return NodeElementKind::Tree;
  }
}
bool stale() {
  PyErr_SetString(PyExc_ReferenceError, "Node binding expired or moved to another owner");
  return false;
}
bool same_method(const char *a, const char *b) {
  return (!a && !b) || (a && b && std::strcmp(a, b) == 0);
}
}

BPYTaskNodeRoot::~BPYTaskNodeRoot() { Py_XDECREF(value); }
BPYTaskNodes::BPYTaskNodes() : bindings(BKE_mixar_node_elements()) { roots.reserve(512); }
BPYTaskNodes::~BPYTaskNodes() {
  BLI_assert(BLI_thread_is_main());
  PyObject *error = PyErr_GetRaisedException();
  if (!BPY_task_node_links_drain(*this)) { PyErr_Clear(); }
  roots.clear();
  PyErr_SetRaisedException(error);
}
bool BPYTaskNodeRoot::valid() const {
  BLI_assert(BLI_thread_is_main());
  if (!BKE_mixar_task_access_registry().contains_handle(owner->handle)) {
    return stale();
  }
  if (view == BPYTaskNodeView::Nodes || view == BPYTaskNodeView::Links ||
      view == BPYTaskNodeView::Inputs || view == BPYTaskNodeView::Outputs ||
      view == BPYTaskNodeView::Method) {
    return parent && parent->valid();
  }
  if (BKE_mixar_node_elements().resolve_owned(token, owner->handle.resource, kind(view)) != address) {
    return stale();
  }
  if (view == BPYTaskNodeView::Tree) {
    const PointerRNA *ptr = pyrna_struct_as_ptr(owner->owner, &RNA_Material);
    if (!ptr) { return false; }
    if (static_cast<Material *>(ptr->data)->nodetree != address) { return stale(); }
    return RNA_pointer_create_discrete(nullptr, &RNA_NodeTree, address).type == rna_type || stale();
  }
  if (!parent || !parent->valid()) { return false; }
  if (view == BPYTaskNodeView::Node) {
    auto *tree = static_cast<bNodeTree *>(parent->address);
    if (BLI_findindex(&tree->nodes, address) < 0) { return stale(); }
    return RNA_pointer_create_discrete(&tree->id, &RNA_Node, address).type == rna_type || stale();
  }
  if (view == BPYTaskNodeView::Link) {
    auto *tree = static_cast<bNodeTree *>(parent->address);
    return BLI_findindex(&tree->links, address) >= 0 || stale();
  }
  auto *node = static_cast<bNode *>(parent->address);
  const auto *sockets = parent->view == BPYTaskNodeView::Inputs ? &node->inputs : &node->outputs;
  if (BLI_findindex(sockets, address) < 0) { return stale(); }
  // Socket type changes can replace default-value storage without freeing the
  // socket address. Never invoke an old wrapper's differently typed getter.
  return RNA_pointer_create_discrete(nullptr, &RNA_NodeSocket, address).type == rna_type || stale();
}

PyObject *BPYTaskNodes::bind(PyObject *value, BPYTaskNodeView view,
                           const BPYTaskMaterialRoot &owner,
                           const BPYTaskNodeRoot *parent, const char *method) {
  BLI_assert(BLI_thread_is_main());
  if (value == Py_None) { return Py_NewRef(value); }
  if (parent && !parent->valid()) { return nullptr; }
  void *address = parent ? parent->address : nullptr;
  NodeElementToken token = parent ? parent->token : NodeElementToken{};
  StructRNA *type = nullptr;
  StructRNA *refined = nullptr;
  switch (view) {
    case BPYTaskNodeView::Tree: type = &RNA_NodeTree; break;
    case BPYTaskNodeView::Node: type = &RNA_Node; break;
    case BPYTaskNodeView::Socket: type = &RNA_NodeSocket; break;
    case BPYTaskNodeView::Link: type = &RNA_NodeLink; break;
    default: break;
  }
  if (type) {
    const PointerRNA *ptr = pyrna_struct_as_ptr(value, type);
    if (!ptr) { return nullptr; }
    address = ptr->data;
    refined = ptr->type;
    token = view == BPYTaskNodeView::Tree ? bindings.bind_owned(address, owner.handle.resource) :
        BKE_mixar_node_elements().publish_owned(address, owner.handle.resource, kind(view), token);
    if (!token) {
      PyErr_SetString(PyExc_RuntimeError, "Node metadata limit or incompatible owner binding");
      return nullptr;
    }
  }
  for (const auto &root : roots) {
    if (root->owner == &owner && root->token.value == token.value && root->view == view &&
        root->parent == parent && root->rna_type == refined && same_method(root->method, method)) {
      return PyCapsule_New(root.get(), "mixar.task.node_root", nullptr);
    }
  }
  if (roots.size() == 512) {
    PyErr_SetString(PyExc_RuntimeError, "Task node binding limit reached");
    return nullptr;
  }
  auto root = std::make_unique<BPYTaskNodeRoot>();
  root->value = Py_NewRef(value);
  root->owner = &owner;
  root->parent = parent;
  root->view = view;
  root->token = token;
  root->address = address;
  root->method = method;
  root->rna_type = refined;
  if (!root->valid()) { return nullptr; }
  if (view == BPYTaskNodeView::Socket && parent &&
      (parent->view == BPYTaskNodeView::Inputs || parent->view == BPYTaskNodeView::Outputs)) {
    const auto *node = static_cast<const bNode *>(parent->address);
    const auto *socket = static_cast<const bNodeSocket *>(address);
    const auto *typeinfo = socket->typeinfo;
    if (typeinfo && socket->default_value && !typeinfo->ext_socket.data &&
        !typeinfo->ext_socket.call && blender::bke::node_is_static_socket_type(*typeinfo) &&
        (socket->type == SOCK_FLOAT || socket->type == SOCK_RGBA || socket->type == SOCK_VECTOR)) {
      std::optional<int> dimensions;
      if (socket->type == SOCK_VECTOR) {
        dimensions = static_cast<const bNodeSocketValueVector *>(socket->default_value)->dimensions;
      }
      if (!dimensions || (*dimensions >= 2 && *dimensions <= 4)) {
        const auto builtin = blender::bke::node_static_socket_type(socket->type, typeinfo->subtype, dimensions);
        if (builtin && *builtin == RNA_struct_identifier(refined)) {
          root->numeric_components = dimensions.value_or(socket->type == SOCK_FLOAT ? 1 : 4);
          root->numeric_type = socket->type;
          root->numeric_subtype = typeinfo->subtype;
          root->numeric_socket_type = typeinfo;
          root->numeric_node_type = node->typeinfo;
        }
      }
    }
  }
  auto *record = root.get();
  roots.push_back(std::move(root));
  return PyCapsule_New(record, "mixar.task.node_root", nullptr);
}
