/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "mixar_task_access_test_support.hh"

#include <array>

namespace blender::mixar::parallel::tests {

static void test_ten_independent_writers()
{
  AccessCoordinator coordinator;
  Rendezvous active_gate(10);
  std::atomic<int> active = 0, maximum = 0;
  std::array<uint64_t, 10> values{};
  std::vector<std::thread> threads;
  for (uint64_t i = 0; i < values.size(); ++i) {
    threads.emplace_back([&, i] {
      auto admitted = coordinator.try_acquire(1, i + 1, {{i + 1, AccessMode::Write}});
      check(bool(admitted.lease), "independent native writer admitted immediately");
      update_max(maximum, active.fetch_add(1) + 1);
      active_gate.arrive_and_wait();
      for (uint64_t n = 0; n < 10000; ++n) {
        values[i] = values[i] * 1664525 + 1013904223;
      }
      active.fetch_sub(1);
    });
  }
  for (auto &thread : threads) {
    thread.join();
  }
  uint64_t reference = 0;
  for (int n = 0; n < 10000; ++n) {
    reference = reference * 1664525 + 1013904223;
  }
  for (const auto value : values) {
    check(value == reference, "each independent write matched serial computation");
  }
  check(maximum == 10, "ten independent leases overlapped");
  check(coordinator.snapshot().active_tasks == 0, "native thread exit releases leases");
  std::puts("PASS independent native writers: 10 overlapping leases (not a bpy benchmark)");
}

static void test_shared_writers_and_readers()
{
  AccessCoordinator coordinator;
  Rendezvous start(10);
  std::atomic<int> writers = 0, readers = 0;
  uint64_t counter = 0, mirror = 0;
  std::vector<std::thread> threads;
  for (uint64_t i = 0; i < 10; ++i) {
    threads.emplace_back([&, i] {
      start.arrive_and_wait();
      for (int n = 0; n < 1000; ++n) {
        const bool write = i % 2 == 0;
        const auto mode = write ? AccessMode::Write : AccessMode::Read;
        /* Reverse resource order to exercise all-or-none acquisition. */
        const std::vector<ResourceAccess> plan = i % 2 ? std::vector<ResourceAccess>{{2, mode},
                                                                                     {1, mode}} :
                                                         std::vector<ResourceAccess>{{1, mode},
                                                                                     {2, mode}};
        auto admitted = acquire_until(coordinator, 1, i + 1, plan);
        check(bool(admitted.lease), "shared access eventually admitted");
        if (write) {
          check(writers.fetch_add(1) == 0, "no overlapping writers");
          check(readers == 0, "writer excludes readers");
          ++counter;
          std::this_thread::yield();
          ++mirror;
          check(writers.fetch_sub(1) == 1, "writer exits alone");
        }
        else {
          readers.fetch_add(1);
          check(writers == 0, "reader excludes writers");
          check(counter == mirror, "reader sees coherent two-resource update");
          readers.fetch_sub(1);
        }
      }
    });
  }
  for (auto &thread : threads) {
    thread.join();
  }
  check(counter == 5000 && mirror == 5000, "no lost updates under write contention");
  check(coordinator.snapshot().active_tasks == 0, "contention left no leases");
  std::puts("PASS shared access: 10000 read/write transactions, no partial reads or lost updates");
}

static void test_readers_overlap()
{
  AccessCoordinator coordinator;
  Rendezvous gate(10);
  std::vector<std::thread> threads;
  for (uint64_t i = 1; i <= 10; ++i) {
    threads.emplace_back([&, i] {
      auto admitted = coordinator.try_acquire(1, i, {{1, AccessMode::Read}});
      check(bool(admitted.lease), "shared reader admitted");
      gate.arrive_and_wait();
    });
  }
  for (auto &thread : threads) {
    thread.join();
  }
  check(coordinator.snapshot().active_tasks == 0, "all readers released");
}

static void test_lifecycle_during_work()
{
  AccessCoordinator coordinator;
  Rendezvous admitted_gate(11), release_gate(11);
  std::vector<std::thread> threads;
  for (uint64_t i = 1; i <= 10; ++i) {
    threads.emplace_back([&, i] {
      auto admitted = coordinator.try_acquire(1, i, {{i, AccessMode::Write}});
      check(bool(admitted.lease), "lifecycle writer admitted");
      admitted_gate.arrive_and_wait();
      release_gate.arrive_and_wait();
    });
  }
  admitted_gate.arrive_and_wait();
  {
    auto barrier = coordinator.request_barrier();
    check(bool(barrier) && !barrier.ready(), "barrier waits for actual writers");
    check(!barrier.advance_epoch(), "cannot invalidate live writer epoch");
    check(coordinator.try_acquire(1, 11, {{11, AccessMode::Write}}).status ==
              AdmissionStatus::Conflict,
          "drain excludes unrelated work");
    release_gate.arrive_and_wait();
    for (auto &thread : threads) {
      thread.join();
    }
    check(barrier.ready(), "drain completed");
    check(barrier.advance_epoch() == 2, "lifecycle invalidated old scene");
  }
  check(coordinator.try_acquire(1, 12, {{1, AccessMode::Write}}).status ==
            AdmissionStatus::StaleEpoch,
        "pending work from old scene rejected");
  check(bool(coordinator.try_acquire(2, 12, {{1, AccessMode::Write}}).lease),
        "new scene accepts work");
}

void test_concurrency()
{
  test_ten_independent_writers();
  test_shared_writers_and_readers();
  test_readers_overlap();
  test_lifecycle_during_work();
  std::puts("PASS concurrent readers and scene-epoch drain");
}

}  // namespace blender::mixar::parallel::tests
