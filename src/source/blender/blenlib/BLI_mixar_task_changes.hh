/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BLI_mixar_native_access.hh"
#include <array>
#include <cassert>
#include <limits>
#include <mutex>

namespace blender::mixar::parallel {
enum ChangeKind : unsigned {
  NoChange = 0,
  GeometryChange = 1,
  TransformChange = 2,
  RelationsChange = 4,
  ShadingChange = 8,
  NodeValueChange = 16,
  NodeGraphChange = 32
};

/** Native metadata only. Recording allocates nothing and holds no Python
 * objects. The mutex never spans native/Python callbacks. 64 admitted roots can
 * identify at most 128 Mesh/Object IDs plus their Scene/collection anchors. */
class TaskChangeJournal {
public:
  struct Entry {
    NativeHandle handle;
    unsigned flags = NoChange;
    uint64_t revision = 0;
  };
  struct Snapshot {
    std::array<Entry, 256> entries{};
    size_t size = 0;
    bool overflow = false;
    uint64_t revision = 0;
  };

private:
  std::mutex mutex_;
  Snapshot state_;

  void record_locked(NativeHandle handle, unsigned flags) {
    if (state_.revision == std::numeric_limits<uint64_t>::max()) {
      state_.overflow = true;
      return;
    }
    ++state_.revision;
    for (size_t i = 0; i < state_.size; ++i) {
      if (state_.entries[i].handle.resource == handle.resource) {
        state_.entries[i].flags |= flags;
        state_.entries[i].revision = state_.revision;
        return;
      }
    }
    if (state_.size == state_.entries.size()) {
      state_.overflow = true; // Never silently report a complete journal.
      return;
    }
    state_.entries[state_.size++] = {handle, flags, state_.revision};
  }

public:
  void record(NativeHandle handle, unsigned flags) {
    if (!handle || flags == NoChange) { return; }
    std::lock_guard lock(mutex_);
    record_locked(handle, flags);
  }
  /** Admission before mutation. A refused new owner does not poison an
   * otherwise complete journal, since the caller must leave storage untouched.
   * Legacy overflow or revision exhaustion makes further admission unsafe. */
  bool try_record(NativeHandle handle, unsigned flags) {
    if (!handle || flags == NoChange) { return false; }
    std::lock_guard lock(mutex_);
    if (state_.overflow || state_.revision == std::numeric_limits<uint64_t>::max()) {
      return false;
    }
    bool known = false;
    for (size_t i = 0; i < state_.size; ++i) {
      known |= state_.entries[i].handle.resource == handle.resource;
    }
    if (!known && state_.size == state_.entries.size()) { return false; }
    record_locked(handle, flags);
    return true;
  }
  // Non-destructive cursor: an acknowledgment never erases a later record.
  // Zero returns the complete attribution journal used at finalization.
  Snapshot snapshot(uint64_t after = 0) {
    std::lock_guard lock(mutex_);
    Snapshot result;
    result.overflow = state_.overflow;
    result.revision = state_.revision;
    for (size_t i = 0; i < state_.size; ++i) {
      if (state_.entries[i].revision > after) {
        result.entries[result.size++] = state_.entries[i];
      }
    }
    return result;
  }
};

/** One worker's journal is retained by its prepared task through join. Main
 * actions capture that pointer explicitly; they never install worker TLS. */
class TaskChangeScope {
  inline static thread_local TaskChangeJournal *current_ = nullptr;
  TaskChangeJournal *journal_;
  TaskChangeJournal *previous_;

public:
  explicit TaskChangeScope(TaskChangeJournal &journal)
      : journal_(&journal), previous_(current_) {
    current_ = &journal;
  }
  ~TaskChangeScope() {
    assert(current_ == journal_);
    current_ = previous_;
  }
  TaskChangeScope(const TaskChangeScope &) = delete;
  TaskChangeScope &operator=(const TaskChangeScope &) = delete;
  static TaskChangeJournal *current() { return current_; }
  static void record(NativeHandle handle, unsigned flags) {
    if (current_) {
      current_->record(handle, flags);
    }
  }
  static bool try_record(NativeHandle handle, unsigned flags) {
    return current_ && current_->try_record(handle, flags);
  }
};
} // namespace blender::mixar::parallel
