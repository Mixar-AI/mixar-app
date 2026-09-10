/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <condition_variable>
#include <cstddef>
#include <map>
#include <memory>
#include <mutex>
#include <thread>
#include <utility>

namespace blender::mixar::parallel {

/**
 * Admission gate between bounded native task operations and legacy destruction.
 *
 * A pin prevents participating retirement paths from beginning destructive
 * work. It does NOT prevent ordinary data edits, discover resources, or
 * validate a pointer obtained before admission. Per-resource ownership is still
 * required.
 *
 * Pins must cover native leaf work only: no waiting for the main thread, Python
 * reattachment, callbacks, or locks held by a retiring caller. Release the pin
 * before any such action. Retirement drains existing pins and blocks new ones.
 * Existing retirement callers may overlap and nest: their existing ownership
 * rules remain responsible for exclusion between legacy destructive operations.
 */
class LifetimeDomain {
  struct State {
    std::mutex mutex;
    std::condition_variable changed;
    std::size_t pins = 0;
    std::size_t retirements = 0;
    std::map<std::thread::id, std::size_t> thread_pins;
  };
  std::shared_ptr<State> state_ = std::make_shared<State>();

public:
  struct Snapshot {
    std::size_t pins;
    std::size_t retirements;
  };

  LifetimeDomain() = default;
  LifetimeDomain(const LifetimeDomain &) = delete;
  LifetimeDomain &operator=(const LifetimeDomain &) = delete;

  Snapshot snapshot() const {
    std::lock_guard lock(state_->mutex);
    return {state_->pins, state_->retirements};
  }

  bool current_thread_pinned() const {
    std::lock_guard lock(state_->mutex);
    return state_->thread_pins.count(std::this_thread::get_id()) != 0;
  }

  /** Nonblocking, thread-affine scope. Failed admission must not touch native
   * data. */
  class Pin {
    std::shared_ptr<State> state_;
    const std::thread::id owner_ = std::this_thread::get_id();

  public:
    explicit Pin(LifetimeDomain &domain) {
      std::lock_guard lock(domain.state_->mutex);
      if (domain.state_->retirements == 0) {
        ++domain.state_->thread_pins[owner_];
        ++domain.state_->pins;
        state_ = domain.state_;
      }
    }
    Pin(const Pin &) = delete;
    Pin &operator=(const Pin &) = delete;
    ~Pin() { release(); }
    void release() {
      if (auto state = std::move(state_)) {
        std::lock_guard lock(state->mutex);
        --state->pins;
        auto found = state->thread_pins.find(owner_);
        if (--found->second == 0) {
          state->thread_pins.erase(found);
        }
        state->changed.notify_all();
      }
    }
    explicit operator bool() const { return bool(state_); }
  };

  /**
   * Closes admission before draining. Must be entered before taking Main/data
   * locks. A false scope reports self-pinning and must not perform destruction.
   * Never hold a pin across a call that could enter a retirement scope.
   */
  class Retirement {
    std::shared_ptr<State> state_;

  public:
    explicit Retirement(LifetimeDomain &domain) {
      std::unique_lock lock(domain.state_->mutex);
      if (domain.state_->thread_pins.count(std::this_thread::get_id()) != 0) {
        return;
      }
      state_ = domain.state_;
      ++state_->retirements;
      state_->changed.wait(lock, [&] { return state_->pins == 0; });
    }
    Retirement(const Retirement &) = delete;
    Retirement &operator=(const Retirement &) = delete;
    ~Retirement() {
      if (state_) {
        std::lock_guard lock(state_->mutex);
        --state_->retirements;
      }
    }
    explicit operator bool() const { return bool(state_); }
  };
};

} // namespace blender::mixar::parallel
