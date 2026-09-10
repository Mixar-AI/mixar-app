/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_node.hh"
#include "bpy_task_creation.hh"
#include "BKE_mixar_node_lifetime.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_node.hh"
#include "BKE_node_tree_update.hh"
#include "BLI_listbase.h"
#include "BLI_mixar_task_changes.hh"
#include "DNA_material_types.h"
#include "DNA_node_types.h"
#include <algorithm>

namespace {
using namespace blender::mixar::parallel;
enum class Failure { None, Stale, Protected, Unsupported, Capacity, Untracked, OtherTree };
bool current(const BPYTaskNodeRoot &root, NodeElementKind kind) {
  return root.address && BKE_mixar_node_elements().resolve_owned(
      root.token, root.owner->handle.resource, kind) == root.address;
}
bool endpoints(const bNodeTree &tree, const bNodeLink &link) {
  return link.fromnode && link.tonode && link.fromsock && link.tosock &&
      BLI_findindex(&tree.nodes, link.fromnode) >= 0 &&
      BLI_findindex(&tree.nodes, link.tonode) >= 0 &&
      BLI_findindex(&link.fromnode->outputs, link.fromsock) >= 0 &&
      BLI_findindex(&link.tonode->inputs, link.tosock) >= 0;
}
Failure remove(const BPYTaskNodeRoot &collection, const BPYTaskNodeRoot *element,
               Material &material, BPYTaskNodes &state) {
  const auto *root = collection.parent;
  if (!root || root->view != BPYTaskNodeView::Tree ||
      !current(*root, NodeElementKind::Tree) || material.nodetree != root->address) {
    return Failure::Stale;
  }
  auto &tree = *material.nodetree;
  if (!tree.typeinfo) { return Failure::Unsupported; }
  LISTBASE_FOREACH (const bNode *, node, &tree.nodes) {
    const auto *type = node->typeinfo;
    if (!type || type->rna_ext.data || type->rna_ext.call || type->rna_ext.free ||
        type->initfunc_api || type->freefunc_api || type->copyfunc_api) {
      return Failure::Unsupported;
    }
  }
  bNodeLink *one = nullptr;
  size_t count = 0;
  if (element) {
    const auto *parent = element;
    while (parent->parent) { parent = parent->parent; }
    if (parent->token.value != root->token.value ||
        element->owner->handle.resource != root->owner->handle.resource) {
      return Failure::OtherTree;
    }
    if (!current(*element, NodeElementKind::Link) ||
        BLI_findindex(&tree.links, element->address) < 0) { return Failure::Stale; }
    one = static_cast<bNodeLink *>(element->address);
    if (!endpoints(tree, *one)) { return Failure::Stale; }
    count = 1;
  } else {
    LISTBASE_FOREACH (const bNodeLink *, link, &tree.links) {
      if (++count > state.retired_links.size() - state.retired_link_count) {
        return Failure::Capacity;
      }
      if (!endpoints(tree, *link)) { return Failure::Stale; }
    }
  }
  if (count > state.retired_links.size() - state.retired_link_count) { return Failure::Capacity; }
  if (count && !TaskChangeScope::try_record(root->owner->handle, ShadingChange | NodeGraphChange)) {
    return Failure::Untracked;
  }
  // Every refusal precedes mutation. No allocation, Python, node callbacks or
  // global invariants below. Retained allocations prevent address reuse until
  // Main has invalidated all registered aliases.
  if (count) {
    BKE_ntree_update_tag_link_removed(&tree);
    root->graph_dirty.store(true);
  }
  auto detach = [&](bNodeLink *link) {
    BKE_mixar_node_element_retire(link);
    BLI_remlink(&tree.links, link);
    link->tosock->link = nullptr;
    state.retired_links[state.retired_link_count++] = {link, &tree.id, root};
    ++state.activity->removed_links;
  };
  if (one) { detach(one); }
  else {
    while (tree.links.first) { detach(static_cast<bNodeLink *>(tree.links.first)); }
  }
  ++state.activity->link_calls;
  return Failure::None;
}
struct Interval {
  BPYTaskNodeValueActivity &activity;
  explicit Interval(BPYTaskNodeValueActivity &value) : activity(value) {
    const unsigned active = ++activity.link_writers;
    unsigned peak = activity.peak_link_writers.load();
    while (peak < active && !activity.peak_link_writers.compare_exchange_weak(peak, active)) {}
  }
  ~Interval() { --activity.link_writers; }
};
}
PyObject *BPY_task_node_links_remove(const BPYTaskNodeRoot &root, const BPYTaskNodeRoot *element) {
  auto &scope = *BPY_task_material_scope();
  auto &state = *scope.creation.materials->nodes;
  const auto waiting = scope.waiting;
  NativeAdmissionStatus status = NativeAdmissionStatus::Conflict;
  Failure failure = Failure::None;
  bool cancelled = false, timed_out = false, failed = false;
  Py_BEGIN_ALLOW_THREADS try {
    auto &registry = BKE_mixar_task_access_registry();
    while (true) {
      cancelled = waiting.cancelled && waiting.cancelled->load();
      timed_out = waiting.enabled && std::chrono::steady_clock::now() >= waiting.deadline;
      if (cancelled || timed_out) { break; }
      const auto changed = registry.change_token();
      {
        NativeAccess access(registry, scope.creation.epoch,
                            {{root.owner->handle.resource, AccessMode::Write}});
        status = access.status();
        if (access) {
          Interval interval(*state.activity);
          auto *id = static_cast<ID *>(access.write(root.owner->handle));
          failure = Failure::Stale;
          if (id && GS(id->name) == ID_MA) {
            failure = id->lib || id->override_library ? Failure::Protected :
                remove(root, element, *reinterpret_cast<Material *>(id), state);
          }
        }
      }
      if (!waiting.enabled || !native_admission_is_transient(status)) { break; }
      if (waiting.conflicts) { ++*waiting.conflicts; }
      if (registry.wait_for_change(changed, std::min(waiting.deadline,
              std::chrono::steady_clock::now() + std::chrono::milliseconds(10))) == NativeWaitStatus::PinnedCaller) {
        failed = true;
        break;
      }
    }
  } catch (...) { failed = true; }
  Py_END_ALLOW_THREADS
  if (cancelled || timed_out || failed) {
    PyErr_SetString(cancelled ? PyExc_InterruptedError : timed_out ? PyExc_TimeoutError : PyExc_RuntimeError,
                    "Native link removal cancelled, timed out or failed");
    return nullptr;
  }
  if (status != NativeAdmissionStatus::Granted) {
    PyErr_SetString(native_admission_is_transient(status) ? PyExc_BlockingIOError : PyExc_ReferenceError,
                    "Link owner is unavailable or expired");
    return nullptr;
  }
  if (failure != Failure::None) {
    PyErr_SetString(failure == Failure::Stale ? PyExc_ReferenceError :
                    failure == Failure::OtherTree ? PyExc_ValueError : PyExc_RuntimeError,
        failure == Failure::Stale ? "Link binding expired or moved owner" :
        failure == Failure::Capacity ? "Task retired-link capacity reached before mutation" :
        failure == Failure::Untracked ? "Link change journal cannot track this mutation" :
        failure == Failure::OtherTree ? "Link must belong to this node tree" :
        "Link removal requires a local native Material node graph");
    return nullptr;
  }
  Py_RETURN_NONE;
}
