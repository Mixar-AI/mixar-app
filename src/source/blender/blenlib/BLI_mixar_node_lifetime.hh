/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <atomic>
#include <cstdint>
#include <limits>
#include <map>
#include <mutex>

namespace blender::mixar::parallel {
enum class NodeElementKind { Tree, Node, Socket, Link };
struct NodeElementToken {
  uint64_t value = 0;
  explicit operator bool() const { return value != 0; }
};

/** Metadata, not a memory pin or an access lease. Publication and resolution
 * require the caller to ALREADY own the native scene access (initially Main).
 * Retirement may run on native destruction threads. No method dereferences a
 * stored address. Tokens are never reused, including after scene replacement.
 * Tree and node retirement invalidate their descendants before storage frees.
 */
class NodeElementRegistry {
  struct Entry {
    void *pointer;
    uint64_t owner, parent;
    NodeElementKind kind;
    size_t bindings = 0;
  };
  std::mutex mutex_;
  std::map<uint64_t, Entry> entries_;
  std::map<void *, uint64_t> addresses_;
  uint64_t next_ = 1;
  size_t capacity_;
  std::atomic<size_t> count_ = 0;

  void erase_tree(uint64_t token) {
    // Depth is bounded by the admitted Tree -> Node -> Socket hierarchy.
    // Restart the scan after recursively erasing a subtree: descendants may
    // have occupied the iterator immediately following their parent.
    while (true) {
      auto child = entries_.end();
      for (auto it = entries_.begin(); it != entries_.end(); ++it) {
        if (it->second.parent == token) {
          child = it;
          break;
        }
      }
      if (child == entries_.end()) {
        break;
      }
      erase_tree(child->first);
    }
    auto found = entries_.find(token);
    if (found != entries_.end()) {
      addresses_.erase(found->second.pointer);
      entries_.erase(found);
    }
  }

public:
  explicit NodeElementRegistry(size_t capacity = 4096) : capacity_(capacity) {}
  NodeElementToken publish_owned(void *pointer, uint64_t owner,
                                 NodeElementKind kind,
                                 NodeElementToken parent = {}) {
    if (!pointer || !owner) {
      return {};
    }
    std::lock_guard lock(mutex_);
    if (kind == NodeElementKind::Tree) {
      if (parent) {
        return {};
      }
    } else {
      auto found = entries_.find(parent.value);
      const auto required = kind == NodeElementKind::Socket
                                ? NodeElementKind::Node
                                : NodeElementKind::Tree;
      if (found == entries_.end() || found->second.owner != owner ||
          found->second.kind != required) {
        return {};
      }
    }
    auto old = addresses_.find(pointer);
    if (old != addresses_.end()) {
      const auto &entry = entries_.at(old->second);
      return entry.owner == owner && entry.parent == parent.value &&
                     entry.kind == kind
                 ? NodeElementToken{old->second}
                 : NodeElementToken{};
    }
    if (entries_.size() >= capacity_ ||
        next_ == std::numeric_limits<uint64_t>::max()) {
      return {};
    }
    const uint64_t token = next_++;
    entries_.emplace(token, Entry{pointer, owner, parent.value, kind});
    try {
      addresses_.emplace(pointer, token);
    } catch (...) {
      entries_.erase(token);
      throw;
    }
    count_.store(entries_.size(), std::memory_order_release);
    return {token};
  }
  void *resolve_owned(NodeElementToken token, uint64_t owner,
                      NodeElementKind kind) {
    std::lock_guard lock(mutex_);
    auto found = entries_.find(token.value);
    return found != entries_.end() && found->second.owner == owner &&
                   found->second.kind == kind
               ? found->second.pointer
               : nullptr;
  }
  /** A tree binding retains metadata, never native storage. Native deletion
   * still invalidates every token immediately. Hold one reference per task
   * until that task has joined and all borrowed records have been destroyed.
   * Publication alone borrows metadata; retain before exposing it to a task.
   */
  bool retain_tree_owned(NodeElementToken token, uint64_t owner) {
    std::lock_guard lock(mutex_);
    auto found = entries_.find(token.value);
    if (found == entries_.end() || found->second.owner != owner ||
        found->second.kind != NodeElementKind::Tree ||
        found->second.bindings == std::numeric_limits<size_t>::max()) {
      return false;
    }
    ++found->second.bindings;
    return true;
  }
  void release_tree(NodeElementToken token, uint64_t owner) {
    std::lock_guard lock(mutex_);
    auto found = entries_.find(token.value);
    if (found == entries_.end() || found->second.owner != owner ||
        found->second.kind != NodeElementKind::Tree ||
        found->second.bindings == 0) {
      return;
    }
    if (--found->second.bindings == 0) {
      erase_tree(token.value);
      count_.store(entries_.size(), std::memory_order_release);
    }
  }
  void retire(void *pointer) {
    // Unpublished/evaluated node destruction normally pays no mutex cost.
    // Publication still requires existing native ownership of that address.
    if (count_.load(std::memory_order_acquire) == 0) {
      return;
    }
    std::lock_guard lock(mutex_);
    auto found = addresses_.find(pointer);
    if (found != addresses_.end()) {
      erase_tree(found->second);
    }
    count_.store(entries_.size(), std::memory_order_release);
  }
  void retire_owner(uint64_t owner) {
    std::lock_guard lock(mutex_);
    for (auto it = entries_.begin(); it != entries_.end();) {
      if (it->second.owner == owner) {
        addresses_.erase(it->second.pointer);
        it = entries_.erase(it);
      } else {
        ++it;
      }
    }
    count_.store(entries_.size(), std::memory_order_release);
  }
  void invalidate_scene() {
    std::lock_guard lock(mutex_);
    addresses_.clear();
    entries_.clear();
    count_.store(0, std::memory_order_release);
  }
};
} // namespace blender::mixar::parallel
