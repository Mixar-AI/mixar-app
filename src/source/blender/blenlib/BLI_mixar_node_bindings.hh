/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BLI_mixar_node_lifetime.hh"
#include <vector>

namespace blender::mixar::parallel {
/** One task's metadata references. Construct/bind under native scene ownership;
 * destroy only after that task's borrowed node records and callbacks drain.
 * Peers can retain the same tree. Native deletion invalidates all peers without
 * waiting for these references; they are not native memory pins.
 */
class NodeTreeBindings {
  struct Binding {
    NodeElementToken token;
    uint64_t owner;
  };
  NodeElementRegistry &registry_;
  std::vector<Binding> bindings_;
  size_t capacity_;

public:
  explicit NodeTreeBindings(NodeElementRegistry &registry, size_t capacity = 128)
      : registry_(registry), capacity_(capacity) {
    bindings_.reserve(capacity);
  }
  NodeTreeBindings(const NodeTreeBindings &) = delete;
  NodeTreeBindings &operator=(const NodeTreeBindings &) = delete;
  ~NodeTreeBindings() {
    for (const auto &binding : bindings_) {
      registry_.release_tree(binding.token, binding.owner);
    }
  }
  NodeElementToken bind_owned(void *tree, uint64_t owner) {
    if (!tree || !owner) {
      return {};
    }
    for (const auto &binding : bindings_) {
      if (binding.owner == owner &&
          registry_.resolve_owned(binding.token, owner, NodeElementKind::Tree) == tree) {
        return binding.token;
      }
    }
    if (bindings_.size() == capacity_) {
      return {};
    }
    const auto token = registry_.publish_owned(tree, owner, NodeElementKind::Tree);
    if (!token || !registry_.retain_tree_owned(token, owner)) {
      return {};
    }
    // Reserved before publication: recording ownership cannot allocate/fail.
    bindings_.push_back({token, owner});
    return token;
  }
};
} // namespace blender::mixar::parallel
