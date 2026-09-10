/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <cassert>
#include <cstddef>
#include <mutex>

namespace blender::mixar::parallel {
/** Admission metadata only. No blocking acquisition across Python or callbacks.
 * Existing unmanaged calls must finish before a batch can be admitted. */
class BatchAdmission {
  mutable std::mutex mutex_;
  bool batch_ = false;
  bool host_ = false;
  bool transition_ = false;
  size_t legacy_ = 0;
  size_t jobs_ = 0;

public:
  bool try_host() {
    std::lock_guard lock(mutex_);
    if (host_ || batch_ || transition_ || legacy_ != 0 || jobs_ != 0) {
      return false;
    }
    host_ = true;
    return true;
  }
  void end_host() {
    std::lock_guard lock(mutex_);
    assert(host_ && !batch_ && legacy_ == 0);
    host_ = false;
  }
  bool host_active() const {
    std::lock_guard lock(mutex_);
    return host_;
  }
  bool exclusion_active() const {
    std::lock_guard lock(mutex_);
    return host_ || batch_ || transition_;
  }
  bool try_batch() {
    std::lock_guard lock(mutex_);
    if (batch_ || transition_ || legacy_ != 0 || jobs_ != 0) {
      return false;
    }
    batch_ = true;
    return true;
  }
  void end_batch() {
    std::lock_guard lock(mutex_);
    assert(batch_ && legacy_ == 0);
    batch_ = false;
  }
  bool try_legacy() {
    std::lock_guard lock(mutex_);
    if (host_ || batch_ || transition_) {
      return false;
    }
    ++legacy_;
    return true;
  }
  void end_legacy() {
    std::lock_guard lock(mutex_);
    assert(legacy_ > 0 && !host_ && !batch_);
    --legacy_;
  }
  bool batch_active() const {
    std::lock_guard lock(mutex_);
    return batch_;
  }
  // A synchronous Main transition reserves before stopping existing jobs.
  // Queued jobs may retain data but cannot start; the caller drains running
  // native actors before replacing scene state. Reentrant transitions reject.
  bool try_transition() {
    std::lock_guard lock(mutex_);
    if (host_ || batch_ || transition_ || legacy_ != 0) {
      return false;
    }
    transition_ = true;
    return true;
  }
  void end_transition() {
    std::lock_guard lock(mutex_);
    assert(transition_ && !host_ && !batch_ && legacy_ == 0);
    transition_ = false;
  }
  bool transition_active() const {
    std::lock_guard lock(mutex_);
    return transition_;
  }
  // Reservation spans queued data, native work, callbacks and final cleanup.
  // A job may be queued under a host, but cannot start until that host closes.
  void reserve_job() {
    std::lock_guard lock(mutex_);
    ++jobs_;
  }
  // Immediate native work must reserve and test eligibility atomically.
  // Unlike a queued WM job, it cannot register pending work under a host.
  bool try_reserve_job() {
    std::lock_guard lock(mutex_);
    if (host_ || batch_ || transition_) {
      return false;
    }
    ++jobs_;
    return true;
  }
  void release_job() {
    std::lock_guard lock(mutex_);
    assert(jobs_ > 0);
    --jobs_;
  }
  bool jobs_may_start() const {
    std::lock_guard lock(mutex_);
    return !host_ && !batch_ && !transition_;
  }
  size_t reserved_jobs() const {
    std::lock_guard lock(mutex_);
    return jobs_;
  }
};
} // namespace blender::mixar::parallel
