/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BLI_mixar_node_bindings.hh"
#include <cassert>
#include <memory>
#include <thread>
using namespace blender::mixar::parallel;
int main() {
  int tree, node, socket, other;
  NodeElementRegistry registry(4);
  NodeElementToken previous;
  // More batches than registry capacity; native trees stay alive throughout.
  for (int batch = 0; batch < 5000; ++batch) {
    NodeElementToken root, child, port;
    {
      NodeTreeBindings first(registry, 1);
      root = first.bind_owned(&tree, 1);
      assert(root && root.value != previous.value);
      assert(first.bind_owned(&tree, 1).value == root.value);
      assert(!first.bind_owned(&other, 1));
      assert(!first.bind_owned(nullptr, 1));
      assert(!first.bind_owned(&tree, 0));
      assert(!registry.retain_tree_owned(root, 2));
      child = registry.publish_owned(&node, 1, NodeElementKind::Node, root);
      port = registry.publish_owned(&socket, 1, NodeElementKind::Socket, child);
      assert(child && port);
      assert(!registry.retain_tree_owned(child, 1));
      registry.release_tree(root, 2); // Wrong owner cannot release a peer.
      registry.release_tree(child, 1);
      {
        NodeTreeBindings second(registry);
        assert(second.bind_owned(&tree, 1).value == root.value);
      }
      assert(registry.resolve_owned(root, 1, NodeElementKind::Tree) == &tree);
      assert(registry.resolve_owned(port, 1, NodeElementKind::Socket) == &socket);
    }
    assert(!registry.resolve_owned(root, 1, NodeElementKind::Tree));
    assert(!registry.resolve_owned(child, 1, NodeElementKind::Node));
    assert(!registry.resolve_owned(port, 1, NodeElementKind::Socket));
    previous = root;
  }
  // Reused addresses and scene replacement must not let stale cleanup release
  // a replacement tree, even with the same native owner identity.
  auto old = std::make_unique<NodeTreeBindings>(registry);
  const auto stale = old->bind_owned(&tree, 1);
  registry.retire(&tree);
  assert(!old->bind_owned(nullptr, 1));
  NodeTreeBindings replacement(registry);
  auto fresh = replacement.bind_owned(&tree, 1);
  assert(fresh && fresh.value != stale.value);
  old.reset();
  assert(registry.resolve_owned(fresh, 1, NodeElementKind::Tree) == &tree);
  registry.invalidate_scene();
  NodeTreeBindings current(registry);
  auto after_load = current.bind_owned(&tree, 1);
  assert(after_load && after_load.value != fresh.value);
  registry.release_tree(fresh, 1);
  assert(registry.resolve_owned(after_load, 1, NodeElementKind::Tree) == &tree);
  // Hold an anchor while concurrent metadata-only clients acquire and release.
  std::vector<std::thread> workers;
  for (int index = 0; index < 8; ++index) {
    workers.emplace_back([&] {
      for (int step = 0; step < 1000; ++step) {
        NodeTreeBindings client(registry);
        assert(client.bind_owned(&tree, 1).value == after_load.value);
      }
    });
  }
  for (auto &worker : workers) {
    worker.join();
  }
  assert(registry.resolve_owned(after_load, 1, NodeElementKind::Tree) == &tree);
}
