/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <utility>
#include <vector>

namespace blender::mixar::parallel {

/**
 * Cooperative resource ownership, independent of Python and Blender data.
 *
 * This does NOT make bpy thread-safe. Callers must discover every resource used
 * by an operation, make all readers/writers participate, and separately pin
 * native object lifetimes. Resource IDs must be unique within an epoch,
 * including after object deletion; never derive them from reusable pointers or
 * mutable names.
 *
 * Admission is nonblocking and all-or-none: no partial leases or lock upgrades.
 * A scheduler retries conflicts without retaining other leases. This primitive
 * does not schedule tasks or guarantee fairness. Its mutex protects metadata
 * only, and is never held while an admitted caller performs work.
 */
enum class AccessMode { Read, Write };

struct ResourceAccess {
  uint64_t resource;
  AccessMode mode;
};

enum class AdmissionStatus {
  Granted,
  Conflict,
  StaleEpoch,
  Closed,
  InvalidPlan,
  DuplicateTask
};

namespace detail {

struct AccessState {
  std::mutex mutex;
  std::condition_variable changed;
  uint64_t revision = 0;
  uint64_t epoch = 1;
  bool closed = false;
  bool barrier = false;
  std::map<uint64_t, std::vector<ResourceAccess>> active;
};

inline bool normalize_plan(std::vector<ResourceAccess> &plan) {
  if (plan.empty()) {
    return false;
  }
  for (const ResourceAccess &access : plan) {
    if (access.resource == 0 ||
        (access.mode != AccessMode::Read && access.mode != AccessMode::Write)) {
      return false;
    }
  }
  std::sort(plan.begin(), plan.end(), [](const auto &a, const auto &b) {
    return a.resource < b.resource;
  });
  std::size_t size = 0;
  for (const ResourceAccess access : plan) {
    if (size != 0 && plan[size - 1].resource == access.resource) {
      if (access.mode == AccessMode::Write) {
        plan[size - 1].mode = AccessMode::Write;
      }
    } else {
      plan[size++] = access;
    }
  }
  plan.resize(size);
  return true;
}

inline bool conflicts(const std::vector<ResourceAccess> &a,
                      const std::vector<ResourceAccess> &b) {
  std::size_t i = 0, j = 0;
  while (i < a.size() && j < b.size()) {
    if (a[i].resource == b[j].resource) {
      if (a[i].mode == AccessMode::Write || b[j].mode == AccessMode::Write) {
        return true;
      }
      ++i;
      ++j;
    } else if (a[i].resource < b[j].resource) {
      ++i;
    } else {
      ++j;
    }
  }
  return false;
}

} // namespace detail

class AccessCoordinator;

/** Move-only. Release only AFTER the admitted operation stops using its
 * resources. Distinct leases can be used on different threads; sharing one
 * mutable handle between threads still requires caller synchronization.
 * Destruction never revokes another task's lease or waits for another task to
 * finish. */
class AccessLease {
private:
  friend class AccessCoordinator;
  std::shared_ptr<detail::AccessState> state_;
  uint64_t task_ = 0;

  AccessLease(std::shared_ptr<detail::AccessState> state, const uint64_t task)
      : state_(std::move(state)), task_(task) {}

public:
  AccessLease() = default;
  AccessLease(const AccessLease &) = delete;
  AccessLease &operator=(const AccessLease &) = delete;
  AccessLease(AccessLease &&other) noexcept = default;

  AccessLease &operator=(AccessLease &&other) noexcept {
    if (this != &other) {
      release();
      state_ = std::move(other.state_);
      task_ = other.task_;
    }
    return *this;
  }

  ~AccessLease() { release(); }

  explicit operator bool() const { return bool(state_); }

  void release() {
    if (auto state = std::move(state_)) {
      std::lock_guard lock(state->mutex);
      state->active.erase(task_);
      ++state->revision;
      state->changed.notify_all();
    }
  }
};

struct Admission {
  AdmissionStatus status;
  AccessLease lease;
};

/**
 * A lifecycle owner closes admission immediately, then polls ready() without
 * holding any lock. Only after ready() and a successful advance_epoch() may it
 * replace scene data. Epoch advance does not itself replace or free data.
 * Destruction aborts an unused barrier, reopening admission unless
 * the coordinator has closed. Never drop the barrier mid-lifecycle operation.
 *
 * Keeping a lease and synchronously waiting for this barrier would deadlock the
 * caller, so barrier owners must use a nonblocking scheduler/main-loop path.
 */
class AccessBarrier {
private:
  friend class AccessCoordinator;
  std::shared_ptr<detail::AccessState> state_;

  explicit AccessBarrier(std::shared_ptr<detail::AccessState> state)
      : state_(std::move(state)) {}

  void release() {
    if (auto state = std::move(state_)) {
      std::lock_guard lock(state->mutex);
      state->barrier = false;
      ++state->revision;
      state->changed.notify_all();
    }
  }

public:
  AccessBarrier() = default;
  AccessBarrier(const AccessBarrier &) = delete;
  AccessBarrier &operator=(const AccessBarrier &) = delete;
  AccessBarrier(AccessBarrier &&other) noexcept = default;

  AccessBarrier &operator=(AccessBarrier &&other) noexcept {
    if (this != &other) {
      release();
      state_ = std::move(other.state_);
    }
    return *this;
  }

  ~AccessBarrier() { release(); }

  explicit operator bool() const { return bool(state_); }

  bool ready() const {
    if (!state_) {
      return false;
    }
    std::lock_guard lock(state_->mutex);
    return state_->active.empty();
  }

  std::optional<uint64_t> advance_epoch() {
    if (!state_) {
      return std::nullopt;
    }
    std::lock_guard lock(state_->mutex);
    if (state_->closed || !state_->active.empty() ||
        state_->epoch == std::numeric_limits<uint64_t>::max()) {
      return std::nullopt;
    }
    ++state_->revision;
    state_->changed.notify_all();
    return ++state_->epoch;
  }
};

struct AccessSnapshot {
  uint64_t epoch;
  std::size_t active_tasks;
  bool barrier;
  bool closed;
};

class AccessCoordinator {
private:
  std::shared_ptr<detail::AccessState> state_ =
      std::make_shared<detail::AccessState>();

public:
  AccessCoordinator() = default;
  AccessCoordinator(const AccessCoordinator &) = delete;
  AccessCoordinator &operator=(const AccessCoordinator &) = delete;

  ~AccessCoordinator() { close(); }

  Admission try_acquire(const uint64_t epoch, const uint64_t task,
                        std::vector<ResourceAccess> plan) {
    if (task == 0 || !detail::normalize_plan(plan)) {
      return {AdmissionStatus::InvalidPlan, {}};
    }
    std::lock_guard lock(state_->mutex);
    if (state_->closed) {
      return {AdmissionStatus::Closed, {}};
    }
    if (epoch != state_->epoch) {
      return {AdmissionStatus::StaleEpoch, {}};
    }
    if (state_->barrier) {
      return {AdmissionStatus::Conflict, {}};
    }
    if (state_->active.count(task) != 0) {
      return {AdmissionStatus::DuplicateTask, {}};
    }
    for (const auto &[active_task, active_plan] : state_->active) {
      if (detail::conflicts(plan, active_plan)) {
        return {AdmissionStatus::Conflict, {}};
      }
    }
    state_->active.emplace(task, std::move(plan));
    return {AdmissionStatus::Granted, AccessLease(state_, task)};
  }

  /** An empty result means another barrier owns admission, or admission is
   * closed. A valid result can still be draining: check ready() before
   * exclusive work. */
  AccessBarrier request_barrier() {
    std::lock_guard lock(state_->mutex);
    if (state_->closed || state_->barrier) {
      return {};
    }
    state_->barrier = true;
    ++state_->revision;
    state_->changed.notify_all();
    return AccessBarrier(state_);
  }

  /** Capture BEFORE attempting admission. After a conflict, drop all native
   * pointers/pins/leases before waiting. A release between attempt and wait is
   * remembered by the revision, so no wakeup is lost. This does not grant a
   * lease: the caller must attempt and validate admission again. */
  uint64_t change_token() const {
    std::lock_guard lock(state_->mutex);
    return state_->revision;
  }

  bool wait_for_change(uint64_t token,
                       std::chrono::steady_clock::time_point deadline) const {
    std::unique_lock lock(state_->mutex);
    return state_->changed.wait_until(lock, deadline, [&] {
      return state_->revision != token || state_->closed;
    });
  }

  AccessSnapshot snapshot() const {
    std::lock_guard lock(state_->mutex);
    return {state_->epoch, state_->active.size(), state_->barrier,
            state_->closed};
  }

  /** Stop admission permanently. Running leases remain valid until their owners
   * release them. The caller must drain them before freeing protected
   * resources. Shared metadata outlives the coordinator if outstanding handles
   * need it. */
  void close() {
    std::lock_guard lock(state_->mutex);
    state_->closed = true;
    ++state_->revision;
    state_->changed.notify_all();
  }
};

} // namespace blender::mixar::parallel
