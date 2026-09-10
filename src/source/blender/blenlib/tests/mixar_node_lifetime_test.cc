/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BLI_mixar_node_lifetime.hh"
#include <cassert>
#include <thread>
#include <vector>
using namespace blender::mixar::parallel;
int main() {
  NodeElementRegistry registry(8);
  int tree, node, socket, link;
  const auto root = registry.publish_owned(&tree, 1, NodeElementKind::Tree);
  const auto child =
      registry.publish_owned(&node, 1, NodeElementKind::Node, root);
  const auto port =
      registry.publish_owned(&socket, 1, NodeElementKind::Socket, child);
  const auto edge =
      registry.publish_owned(&link, 1, NodeElementKind::Link, root);
  assert(root && child && port && edge);
  assert(!registry.publish_owned(&socket, 2, NodeElementKind::Socket, child));
  assert(!registry.publish_owned(&socket, 1, NodeElementKind::Socket, root));
  assert(registry.publish_owned(&node, 1, NodeElementKind::Node, root).value ==
         child.value);
  assert(!registry.resolve_owned(child, 2, NodeElementKind::Node));
  assert(!registry.resolve_owned(child, 1, NodeElementKind::Socket));
  registry.retire(&node);
  assert(!registry.resolve_owned(child, 1, NodeElementKind::Node));
  assert(!registry.resolve_owned(port, 1, NodeElementKind::Socket));
  assert(registry.resolve_owned(edge, 1, NodeElementKind::Link) == &link);
  const auto replacement =
      registry.publish_owned(&node, 1, NodeElementKind::Node, root);
  assert(replacement.value != child.value);
  registry.retire(&tree);
  assert(!registry.resolve_owned(edge, 1, NodeElementKind::Link));
  assert(!registry.resolve_owned(replacement, 1, NodeElementKind::Node));
  const auto root2 = registry.publish_owned(&tree, 1, NodeElementKind::Tree);
  registry.invalidate_scene();
  assert(!registry.resolve_owned(root2, 1, NodeElementKind::Tree));
  assert(registry.publish_owned(&tree, 1, NodeElementKind::Tree).value !=
         root2.value);
  registry.retire_owner(1);
  // Contending metadata participants never dereference these token addresses.
  std::vector<std::thread> workers;
  for (int index = 0; index < 8; ++index) {
    workers.emplace_back([&, index] {
      int address;
      for (int step = 0; step < 1000; ++step) {
        auto token =
            registry.publish_owned(&address, index + 1, NodeElementKind::Tree);
        assert(token);
        assert(registry.resolve_owned(token, index + 1,
                                      NodeElementKind::Tree) == &address);
        registry.retire(&address);
        assert(
            !registry.resolve_owned(token, index + 1, NodeElementKind::Tree));
      }
    });
  }
  for (auto &worker : workers) {
    worker.join();
  }
  NodeElementRegistry bounded(1);
  assert(bounded.publish_owned(&tree, 1, NodeElementKind::Tree));
  assert(!bounded.publish_owned(&node, 1, NodeElementKind::Tree));
}
