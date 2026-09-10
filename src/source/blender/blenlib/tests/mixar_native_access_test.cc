/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "BLI_mixar_native_access.hh"

#include <atomic>
#include <cassert>
#include <chrono>
#include <thread>

using namespace blender::mixar::parallel;

static void lifetime_and_identity() {
  LifetimeDomain lifetime;
  NativeAccessRegistry registry(lifetime);
  int value = 7;
  const auto handle = registry.publish(&value, 1);
  assert(handle);
  assert(registry.publish(&value, 1).resource == handle.resource);
  assert(!registry.publish(&value, 2));
  assert(!registry.publish(nullptr, 1));
  assert(!registry.publish(&value, 0));
  {
    NativeAccess writer(registry, 1, {{handle.resource, AccessMode::Write}});
    assert(writer);
    assert(writer.write(handle) == &value);
    assert(writer.read(handle) == &value);
    assert(!writer.read({handle.resource + 1}));
    NativeAccess conflict(registry, 1, {{handle.resource, AccessMode::Read}});
    assert(conflict.status() == NativeAdmissionStatus::Conflict);
    assert(!conflict.read(handle));
    assert(lifetime.snapshot().pins == 1);
    assert(!registry.retire(&value, 1));
  }
  assert(lifetime.snapshot().pins == 0);
  {
    NativeAccess reader(registry, 1, {{handle.resource, AccessMode::Read}});
    NativeAccess other(registry, 1, {{handle.resource, AccessMode::Read}});
    assert(reader && other);
    assert(!reader.write(handle));
  }
  assert(registry.retire(&value, 1));
  const auto replacement = registry.publish(&value, 2);
  assert(replacement && replacement.resource != handle.resource);
  assert(registry.retire(&value,
                         1)); // Delayed old-generation retirement is harmless.
  {
    NativeAccess stale(registry, 1, {{handle.resource, AccessMode::Write}});
    assert(stale.status() == NativeAdmissionStatus::StaleHandle);
    assert(!stale.write(handle));
    NativeAccess fresh(registry, 1, {{replacement.resource, AccessMode::Read}});
    assert(fresh && fresh.read(replacement) == &value);
  }
  {
    auto barrier = registry.request_barrier();
    assert(barrier.ready());
    assert(barrier.advance_epoch() == 2);
    NativeAccess denied(registry, 2,
                        {{replacement.resource, AccessMode::Read}});
    assert(denied.status() == NativeAdmissionStatus::Conflict);
    assert(lifetime.snapshot().pins == 0);
  }
  NativeAccess old_epoch(registry, 1,
                         {{replacement.resource, AccessMode::Read}});
  assert(old_epoch.status() == NativeAdmissionStatus::StaleEpoch);
  registry.close();
  NativeAccess closed(registry, 2, {{replacement.resource, AccessMode::Read}});
  assert(closed.status() == NativeAdmissionStatus::Closed);
  assert(lifetime.snapshot().pins == 0);
}

static void readers_drain_before_retirement() {
  LifetimeDomain lifetime;
  NativeAccessRegistry registry(lifetime);
  int value = 17;
  const auto handle = registry.publish(&value, 1);
  std::atomic<bool> ready = false;
  std::thread worker([&] {
    NativeAccess read(registry, 1, {{handle.resource, AccessMode::Read}});
    assert(read);
    ready = true;
    const auto deadline =
        std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (!lifetime.snapshot().retirements) {
      assert(std::chrono::steady_clock::now() < deadline);
      std::this_thread::yield();
    }
    assert(*static_cast<const int *>(read.read(handle)) == 17);
    NativeAccess late(registry, 1, {{handle.resource, AccessMode::Read}});
    assert(late.status() == NativeAdmissionStatus::Retiring);
    assert(!registry.publish(&value, 1));
  });
  while (!ready) {
    std::this_thread::yield();
  }
  {
    LifetimeDomain::Retirement outer(lifetime);
    assert(outer);
    assert(registry.retire(&value, 1));
    value = 0;
  }
  worker.join();
  NativeAccess stale(registry, 1, {{handle.resource, AccessMode::Read}});
  assert(stale.status() == NativeAdmissionStatus::StaleHandle);
}

static void ten_independent_and_conflicting_writers() {
  LifetimeDomain lifetime;
  NativeAccessRegistry registry(lifetime);
  int values[10] = {};
  NativeHandle handles[10];
  for (int i = 0; i < 10; ++i) {
    handles[i] = registry.publish(&values[i], i + 1);
  }
  std::atomic<int> ready = 0;
  std::vector<std::thread> threads;
  for (int i = 0; i < 10; ++i) {
    threads.emplace_back([&, i] {
      {
        NativeAccess access(registry, 1,
                            {{handles[i].resource, AccessMode::Write}});
        assert(access);
        ++ready;
        const auto deadline =
            std::chrono::steady_clock::now() + std::chrono::seconds(5);
        while (ready != 10) {
          assert(std::chrono::steady_clock::now() < deadline);
          std::this_thread::yield();
        }
        ++*static_cast<int *>(access.write(handles[i]));
      }
      for (int j = 0; j < 1000;) {
        NativeAccess access(registry, 1,
                            {{handles[0].resource, AccessMode::Write}});
        if (!access) {
          assert(access.status() == NativeAdmissionStatus::Conflict);
          std::this_thread::yield();
          continue;
        }
        ++*static_cast<int *>(access.write(handles[0]));
        ++j;
      }
    });
  }
  for (auto &thread : threads) {
    thread.join();
  }
  assert(values[0] == 10001);
  for (int i = 1; i < 10; ++i) {
    assert(values[i] == 1);
  }
  assert(lifetime.snapshot().pins == 0);
  assert(registry.snapshot().active_tasks == 0);
}

static void scene_replacement_invalidates_reused_addresses() {
  LifetimeDomain lifetime;
  NativeAccessRegistry registry(lifetime);
  int value = 17, other = 42;
  auto handle = registry.publish(&value, 1);
  auto other_handle = registry.publish(&other, 2);
  {
    NativeAccess read(registry, 1, {{handle.resource, AccessMode::Read}});
    assert(read && !registry.invalidate_scene());
    assert(registry.snapshot().epoch == 1 && registry.contains_handle(handle));
  }
  {
    auto barrier = registry.request_barrier();
    assert(!registry.invalidate_scene());
    assert(registry.snapshot().epoch == 1 && registry.contains_handle(handle));
  }
  std::atomic<bool> reading = false;
  std::thread worker([&] {
    NativeAccess read(registry, 1, {{handle.resource, AccessMode::Read}});
    assert(read);
    reading = true;
    const auto deadline =
        std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (!lifetime.snapshot().retirements) {
      assert(std::chrono::steady_clock::now() < deadline);
      std::this_thread::yield();
    }
    assert(*static_cast<const int *>(read.read(handle)) == 17);
  });
  while (!reading) {
    std::this_thread::yield();
  }
  {
    LifetimeDomain::Retirement replacement(lifetime);
    assert(registry.invalidate_scene());
    assert(registry.snapshot().epoch == 2);
    assert(!registry.contains_handle(handle) &&
           !registry.contains_handle(other_handle));
    assert(!registry.publish(&value, 1));
    value = 99;
  }
  worker.join();
  const auto fresh = registry.publish(&value, 1);
  assert(fresh && fresh.resource != handle.resource);
  NativeAccess stale_handle(registry, 2, {{handle.resource, AccessMode::Read}});
  assert(stale_handle.status() == NativeAdmissionStatus::StaleHandle);
  NativeAccess stale_epoch(registry, 1, {{fresh.resource, AccessMode::Read}});
  assert(stale_epoch.status() == NativeAdmissionStatus::StaleEpoch);
  NativeAccess read(registry, 2, {{fresh.resource, AccessMode::Read}});
  assert(read && *static_cast<const int *>(read.read(fresh)) == 99);
}

int main() {
  lifetime_and_identity();
  readers_drain_before_retirement();
  ten_independent_and_conflicting_writers();
  scene_replacement_invalidates_reused_addresses();
}
