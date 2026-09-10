/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "BLI_mixar_lifetime_access.hh"
#include "mixar_task_access_test_support.hh"

#include <vector>

using namespace blender::mixar::parallel;
using namespace blender::mixar::parallel::tests;

int main() {
  LifetimeDomain domain;
  {
    LifetimeDomain::Pin pin(domain);
    check(bool(pin), "initial pin");
    LifetimeDomain::Retirement invalid(domain);
    check(!invalid, "self-pinned retirement must be rejected without waiting");
    check(domain.snapshot().retirements == 0,
          "rejected retirement changed admission");
  }

  std::atomic<bool> may_release = false;
  std::atomic<int> data_reads = 0;
  Rendezvous pinned(11);
  std::vector<std::thread> workers;
  for (int i = 0; i < 10; ++i) {
    workers.emplace_back([&] {
      LifetimeDomain::Pin pin(domain);
      check(bool(pin), "independent pin admitted");
      pinned.arrive_and_wait();
      const auto deadline =
          std::chrono::steady_clock::now() + std::chrono::seconds(10);
      while (!may_release.load()) {
        check(std::chrono::steady_clock::now() < deadline,
              "pin release deadline");
        std::this_thread::yield();
      }
      ++data_reads;
    });
  }
  pinned.arrive_and_wait();
  check(domain.snapshot().pins == 10, "ten pins overlap");
  std::atomic<bool> destructive_work = false;
  std::thread retire([&] {
    LifetimeDomain::Retirement scope(domain);
    check(bool(scope), "retirement admission");
    check(data_reads.load() == 10,
          "destruction began before native work ended");
    destructive_work = true;
  });
  const auto deadline =
      std::chrono::steady_clock::now() + std::chrono::seconds(10);
  while (domain.snapshot().retirements == 0) {
    check(std::chrono::steady_clock::now() < deadline,
          "retirement publication deadline");
    std::this_thread::yield();
  }
  check(!destructive_work.load(), "retirement did not drain pins");
  {
    LifetimeDomain::Pin denied(domain);
    check(!denied, "new pin extended a draining retirement");
  }
  may_release = true;
  for (auto &thread : workers) {
    thread.join();
  }
  retire.join();
  check(destructive_work.load(), "retirement never ran");

  /* Existing legacy destruction must remain able to nest and run on multiple
   * threads. Serializing these writers would deadlock parent/child native jobs.
   */
  Rendezvous retiring(2);
  {
    LifetimeDomain::Retirement parent(domain);
    LifetimeDomain::Retirement nested(domain);
    std::thread child([&] {
      LifetimeDomain::Retirement other(domain);
      check(bool(other), "concurrent retirement");
      retiring.arrive_and_wait();
    });
    retiring.arrive_and_wait();
    child.join();
    check(domain.snapshot().retirements == 2, "nested retirement accounting");
  }
  {
    LifetimeDomain::Pin reopened(domain);
    check(bool(reopened), "retirement did not reopen pin admission");
  }
  check(domain.snapshot().pins == 0 && domain.snapshot().retirements == 0,
        "scope leak");
  std::puts("LIFETIME_ACCESS_PASSED");
}
