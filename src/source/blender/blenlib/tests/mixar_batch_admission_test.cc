/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BLI_mixar_batch_admission.hh"
#include <atomic>
#include <thread>
#include <vector>

using blender::mixar::parallel::BatchAdmission;
int main() {
  BatchAdmission gate;
  assert(!gate.batch_active());
  assert(gate.try_legacy());
  assert(gate.try_legacy());
  assert(!gate.try_batch());
  gate.end_legacy();
  assert(!gate.try_batch());
  gate.end_legacy();
  assert(gate.try_batch());
  assert(gate.batch_active());
  assert(!gate.try_batch() && !gate.try_legacy());
  gate.end_batch();
  assert(gate.try_legacy());
  gate.end_legacy();

  assert(gate.try_legacy());
  assert(!gate.try_host());
  gate.end_legacy();
  assert(gate.try_host() && gate.host_active() && gate.exclusion_active());
  assert(!gate.try_host() && !gate.try_legacy());
  for (int i = 0; i < 2; ++i) {
    assert(gate.try_batch());
    assert(!gate.try_batch() && !gate.try_host() && !gate.try_legacy());
    gate.end_batch();
    assert(!gate.batch_active() && gate.host_active());
    assert(!gate.try_legacy());
  }
  gate.end_host();
  assert(!gate.exclusion_active());
  assert(gate.try_batch());
  assert(!gate.try_host());
  gate.end_batch();

  assert(gate.reserved_jobs() == 0);
  assert(gate.try_reserve_job());
  assert(!gate.try_host() && !gate.try_batch());
  gate.release_job();
  assert(gate.try_host());
  assert(!gate.try_reserve_job() && gate.reserved_jobs() == 0);
  assert(gate.try_batch());
  assert(!gate.try_reserve_job() && gate.reserved_jobs() == 0);
  gate.end_batch();
  gate.end_host();
  gate.reserve_job();
  gate.reserve_job();
  assert(gate.reserved_jobs() == 2 && gate.jobs_may_start());
  assert(!gate.try_host() && !gate.try_batch());
  gate.release_job();
  assert(!gate.try_host());
  gate.release_job();
  assert(gate.try_host());
  gate.reserve_job();
  assert(!gate.jobs_may_start() && !gate.try_batch());
  gate.end_host();
  assert(gate.jobs_may_start() && !gate.try_host() && !gate.try_batch());
  gate.release_job();

  assert(gate.try_host() && !gate.try_transition());
  gate.end_host();
  assert(gate.try_batch() && !gate.try_transition());
  gate.end_batch();
  assert(gate.try_legacy() && !gate.try_transition());
  gate.end_legacy();
  gate.reserve_job(); // A transition reserves BEFORE the owner stops jobs.
  assert(gate.try_transition() && gate.transition_active());
  assert(!gate.try_transition() && gate.exclusion_active());
  std::vector<std::thread> excluded;
  for (int i = 0; i < 10; ++i) {
    excluded.emplace_back([&] {
      for (int j = 0; j < 1000; ++j) {
        assert(!gate.try_host() && !gate.try_batch() && !gate.try_legacy());
        assert(!gate.try_reserve_job() && !gate.jobs_may_start());
        gate.reserve_job(); // Queueing remains possible; starting does not.
        assert(!gate.jobs_may_start());
        gate.release_job();
      }
    });
  }
  for (auto &thread : excluded) {
    thread.join();
  }
  gate.release_job();
  gate.end_transition();
  assert(!gate.transition_active() && !gate.exclusion_active());
  assert(gate.jobs_may_start() && gate.try_host());
  gate.end_host();

  std::atomic<bool> start = false, owning = false;
  std::atomic<int> readers = 0, job_readers = 0;
  std::vector<std::thread> threads;
  for (int i = 0; i < 10; ++i) {
    threads.emplace_back([&, i] {
      while (!start) {
        std::this_thread::yield();
      }
      for (int step = 0; step < 20000; ++step) {
        if (i % 2) {
          const bool immediate = (step % 2) == 0;
          const bool acquired =
              immediate ? gate.try_reserve_job() : (gate.reserve_job(), true);
          if (acquired && gate.jobs_may_start()) {
            ++job_readers;
            assert(!owning);
            --job_readers;
          }
          if (acquired) {
            gate.release_job();
          }
        } else if (gate.try_legacy()) {
          ++readers;
          assert(!owning);
          --readers;
          gate.end_legacy();
        }
      }
    });
  }
  start = true;
  for (int step = 0; step < 20000; ++step) {
    const bool host = (step % 2) != 0;
    if (host ? gate.try_host() : gate.try_batch()) {
      owning = true;
      assert(readers == 0 && job_readers == 0);
      assert(!gate.try_legacy());
      if (host) {
        // Native jobs can be queued under this host before its batch starts.
        if (gate.try_batch()) {
          assert(!gate.try_legacy() && job_readers == 0);
          gate.end_batch();
        }
      }
      owning = false;
      if (host) {
        gate.end_host();
      } else {
        gate.end_batch();
      }
    }
  }
  for (auto &thread : threads) {
    thread.join();
  }
  assert(readers == 0 && job_readers == 0 && !gate.exclusion_active());
  assert(gate.reserved_jobs() == 0 && gate.jobs_may_start());
  assert(gate.try_batch());
  gate.end_batch();
}
