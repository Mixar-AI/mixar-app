/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "BLI_mixar_native_access.hh"
#include <cassert>
#include <future>

using namespace blender::mixar::parallel;
using namespace std::chrono_literals;

int main() {
  LifetimeDomain lifetime;
  NativeAccessRegistry registry(lifetime);
  int value = 42;
  const auto handle = registry.publish(&value, 1);
  auto deadline = [] { return std::chrono::steady_clock::now() + 3s; };
  uint64_t token;
  std::future<NativeWaitStatus> waiting;
  {
    NativeAccess owner(registry, 1, {{handle.resource, AccessMode::Write}});
    assert(owner);
    token = registry.change_token();
    assert(registry.wait_for_change(token, deadline()) ==
           NativeWaitStatus::PinnedCaller);
    std::promise<void> attempted;
    auto ready = attempted.get_future();
    waiting = std::async(std::launch::async, [&] {
      const auto observed = registry.change_token();
      {
        NativeAccess conflict(registry, 1,
                              {{handle.resource, AccessMode::Read}});
        assert(conflict.status() == NativeAdmissionStatus::Conflict);
      }
      assert(!lifetime.current_thread_pinned());
      attempted.set_value();
      return registry.wait_for_change(observed, deadline());
    });
    assert(ready.wait_for(3s) == std::future_status::ready);
    assert(waiting.wait_for(20ms) == std::future_status::timeout);
  }
  assert(waiting.get() == NativeWaitStatus::Changed);
  assert(lifetime.snapshot().pins == 0);
  // Release occurred BEFORE this wait; the token must remember it.
  assert(registry.wait_for_change(token, deadline()) ==
         NativeWaitStatus::Changed);
  token = registry.change_token();
  assert(
      registry.wait_for_change(token, std::chrono::steady_clock::now() + 5ms) ==
      NativeWaitStatus::TimedOut);
  {
    NativeAccess reader(registry, 1, {{handle.resource, AccessMode::Read}});
    assert(reader && *static_cast<const int *>(reader.read(handle)) == 42);
  }
  auto barrier = registry.request_barrier();
  token = registry.change_token();
  assert(barrier.ready() && barrier.advance_epoch() == 2);
  assert(registry.wait_for_change(token, deadline()) ==
         NativeWaitStatus::Changed);
  token = registry.change_token();
  barrier = {};
  assert(registry.wait_for_change(token, deadline()) ==
         NativeWaitStatus::Changed);
  token = registry.change_token();
  registry.close();
  assert(registry.wait_for_change(token, deadline()) ==
         NativeWaitStatus::Changed);
  assert(registry.wait_for_change(registry.change_token(), deadline()) ==
         NativeWaitStatus::Changed);
  NativeAccess closed(registry, 2, {{handle.resource, AccessMode::Read}});
  assert(closed.status() == NativeAdmissionStatus::Closed);
}
