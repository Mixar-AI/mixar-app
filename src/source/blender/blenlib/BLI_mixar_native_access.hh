/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLI_mixar_lifetime_access.hh"
#include "BLI_mixar_task_access.hh"

namespace blender::mixar::parallel {

/** Opaque, never-reused identity. Contains no dereferenceable native address.
 */
struct NativeHandle {
  uint64_t resource = 0;
  explicit operator bool() const { return resource != 0; }
};

enum class NativeAdmissionStatus {
  Granted,
  Conflict,
  Retiring,
  StaleHandle,
  StaleEpoch,
  Closed,
  InvalidPlan,
};

enum class NativeWaitStatus { Changed, TimedOut, PinnedCaller };

/** Both refusals happen before pointer exposure or mutation. Retirement is
 * domain-wide and can concern an unrelated ID; revalidate the handle on retry.
 * Stale handles/epochs and closed registries are terminal. */
inline bool native_admission_is_transient(NativeAdmissionStatus status) {
  return status == NativeAdmissionStatus::Conflict ||
         status == NativeAdmissionStatus::Retiring;
}

class NativeAccess;

/**
 * Cooperative native resource registry. Publication requires existing native
 * ownership of a live pointer; this class cannot validate an arbitrary address.
 * The generation is the owner's stable identity, not a mutable name.
 *
 * Access pins participating destruction BEFORE resolving handles and acquires
 * the complete read/write plan before exposing any pointer. Retirement removes
 * handles before the caller frees memory. The caller must keep its outer native
 * retirement scope through actual destruction. All other reads/writes still
 * need to participate; this registry does not make unaudited native APIs safe.
 */
class NativeAccessRegistry {
  friend class NativeAccess;
  struct Entry {
    void *pointer;
    uint64_t generation;
  };
  LifetimeDomain &lifetime_;
  std::mutex mutex_;
  std::map<uint64_t, Entry> entries_;
  std::map<void *, uint64_t> handles_;
  uint64_t next_resource_ = 1;
  uint64_t next_operation_ = 1;
  AccessCoordinator coordinator_;

public:
  explicit NativeAccessRegistry(LifetimeDomain &lifetime)
      : lifetime_(lifetime) {}
  NativeAccessRegistry(const NativeAccessRegistry &) = delete;
  NativeAccessRegistry &operator=(const NativeAccessRegistry &) = delete;

  NativeHandle publish(void *pointer, uint64_t generation) {
    if (!pointer || !generation) {
      return {};
    }
    LifetimeDomain::Pin pin(lifetime_);
    if (!pin) {
      return {};
    }
    std::lock_guard lock(mutex_);
    auto existing = handles_.find(pointer);
    if (existing != handles_.end()) {
      return entries_.at(existing->second).generation == generation
                 ? NativeHandle{existing->second}
                 : NativeHandle{};
    }
    if (next_resource_ == std::numeric_limits<uint64_t>::max()) {
      return {};
    }
    const uint64_t resource = next_resource_++;
    entries_.emplace(resource, Entry{pointer, generation});
    try {
      handles_.emplace(pointer, resource);
    } catch (...) {
      entries_.erase(resource);
      throw;
    }
    return {resource};
  }

  /** Caller holds an outer retirement scope until memory destruction ends.
   * Missing/mismatched generations are a no-op, including delayed callbacks.
   * False means self-pinning: the caller must not continue destruction. */
  bool retire(void *pointer, uint64_t generation) {
    LifetimeDomain::Retirement retirement(lifetime_);
    if (!retirement) {
      return false;
    }
    std::lock_guard lock(mutex_);
    auto found = handles_.find(pointer);
    if (found != handles_.end() &&
        entries_.at(found->second).generation == generation) {
      entries_.erase(found->second);
      handles_.erase(found);
    }
    return true;
  }

  AccessSnapshot snapshot() const { return coordinator_.snapshot(); }
  /** Invalidate even IDs that a scene replacement restores in place. Caller
   * retains an outer retirement scope through replacement. Never reset the
   * resource counter: the same address/generation must get a fresh handle.
   * False means self-pinning, another barrier, or epoch exhaustion. */
  bool invalidate_scene() {
    LifetimeDomain::Retirement retirement(lifetime_);
    if (!retirement) {
      return false;
    }
    auto barrier = coordinator_.request_barrier();
    if (!barrier.ready() || !barrier.advance_epoch()) {
      return false;
    }
    std::lock_guard lock(mutex_);
    entries_.clear();
    handles_.clear();
    return true;
  }
  /** Metadata check only, not native admission. Main dispatch uses this while
   * owning an exclusive barrier and excluding other legacy actors. */
  bool contains_handle(NativeHandle handle) {
    std::lock_guard lock(mutex_);
    return entries_.count(handle.resource) != 0;
  }
  uint64_t change_token() const { return coordinator_.change_token(); }
  /** Native-only wait. No Python attachment, resource ownership or raw pointers
   * may span this call. Self-pinning is rejected without waiting. */
  NativeWaitStatus
  wait_for_change(uint64_t token,
                  std::chrono::steady_clock::time_point deadline) const {
    if (lifetime_.current_thread_pinned()) {
      return NativeWaitStatus::PinnedCaller;
    }
    return coordinator_.wait_for_change(token, deadline)
               ? NativeWaitStatus::Changed
               : NativeWaitStatus::TimedOut;
  }
  AccessBarrier request_barrier() { return coordinator_.request_barrier(); }
  void close() { coordinator_.close(); }
};

/**
 * Thread-affine, nonblocking native leaf scope. No Python, callbacks,
 * event-loop waits, lock upgrades or reattachment while granted. Pointers must
 * not escape. Failed admission releases both ownership and lifetime protection
 * immediately.
 */
class NativeAccess {
  struct Resolved {
    uint64_t resource;
    void *pointer;
    AccessMode mode;
  };
  LifetimeDomain::Pin pin_;
  AccessLease lease_;
  std::vector<Resolved> resolved_;
  NativeAdmissionStatus status_ = NativeAdmissionStatus::InvalidPlan;

  void fail(NativeAdmissionStatus status) {
    status_ = status;
    resolved_.clear();
    lease_.release();
    pin_.release();
  }

public:
  NativeAccess(NativeAccessRegistry &registry, uint64_t epoch,
               std::vector<ResourceAccess> plan)
      : pin_(registry.lifetime_) {
    if (!pin_) {
      fail(NativeAdmissionStatus::Retiring);
      return;
    }
    if (!detail::normalize_plan(plan)) {
      fail(NativeAdmissionStatus::InvalidPlan);
      return;
    }
    uint64_t operation;
    {
      std::lock_guard lock(registry.mutex_);
      for (const auto &access : plan) {
        const auto found = registry.entries_.find(access.resource);
        if (found == registry.entries_.end()) {
          fail(NativeAdmissionStatus::StaleHandle);
          return;
        }
        resolved_.push_back(
            {access.resource, found->second.pointer, access.mode});
      }
      if (registry.next_operation_ == std::numeric_limits<uint64_t>::max()) {
        fail(NativeAdmissionStatus::Closed);
        return;
      }
      operation = registry.next_operation_++;
    }
    auto admission =
        registry.coordinator_.try_acquire(epoch, operation, std::move(plan));
    switch (admission.status) {
    case AdmissionStatus::Granted:
      lease_ = std::move(admission.lease);
      status_ = NativeAdmissionStatus::Granted;
      return;
    case AdmissionStatus::Conflict:
      fail(NativeAdmissionStatus::Conflict);
      return;
    case AdmissionStatus::StaleEpoch:
      fail(NativeAdmissionStatus::StaleEpoch);
      return;
    case AdmissionStatus::Closed:
      fail(NativeAdmissionStatus::Closed);
      return;
    default:
      fail(NativeAdmissionStatus::InvalidPlan);
    }
  }
  NativeAccess(const NativeAccess &) = delete;
  NativeAccess &operator=(const NativeAccess &) = delete;
  NativeAdmissionStatus status() const { return status_; }
  explicit operator bool() const {
    return status_ == NativeAdmissionStatus::Granted;
  }

  const void *read(NativeHandle handle) const {
    for (const auto &item : resolved_) {
      if (item.resource == handle.resource) {
        return item.pointer;
      }
    }
    return nullptr;
  }

  void *write(NativeHandle handle) const {
    for (const auto &item : resolved_) {
      if (item.resource == handle.resource && item.mode == AccessMode::Write) {
        return item.pointer;
      }
    }
    return nullptr;
  }
};

} // namespace blender::mixar::parallel
