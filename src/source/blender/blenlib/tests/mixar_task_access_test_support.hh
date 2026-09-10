/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLI_mixar_task_access.hh"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <thread>

namespace blender::mixar::parallel::tests {

inline void check(const bool condition, const char *message)
{
  if (!condition) {
    std::fprintf(stderr, "FAIL: %s\n", message);
    std::abort();
  }
}

/** Test-only rendezvous with a deadline: a broken admission rule must fail, not hang. */
class Rendezvous {
 private:
  std::mutex mutex_;
  std::condition_variable condition_;
  const int expected_;
  int arrived_ = 0;

 public:
  explicit Rendezvous(const int expected) : expected_(expected) {}

  void arrive_and_wait()
  {
    std::unique_lock lock(mutex_);
    ++arrived_;
    condition_.notify_all();
    check(
        condition_.wait_for(lock, std::chrono::seconds(10), [&] { return arrived_ == expected_; }),
        "rendezvous timed out");
  }
};

inline Admission acquire_until(AccessCoordinator &coordinator,
                               const uint64_t epoch,
                               const uint64_t task,
                               const std::vector<ResourceAccess> &plan)
{
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(10);
  while (true) {
    auto admission = coordinator.try_acquire(epoch, task, plan);
    if (admission.status != AdmissionStatus::Conflict) {
      return admission;
    }
    check(std::chrono::steady_clock::now() < deadline, "admission retry timed out");
    std::this_thread::yield();
  }
}

inline void update_max(std::atomic<int> &maximum, const int value)
{
  int previous = maximum.load();
  while (previous < value && !maximum.compare_exchange_weak(previous, value)) {
  }
}

void test_lifecycle();
void test_concurrency();

}  // namespace blender::mixar::parallel::tests
