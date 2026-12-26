/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>

namespace blender {
/* Background QA can sample the active native scopes without debugger access.
 * Wall samples, including waits, are distinct from CPU time. No scene pointers
 * are visible to the observer. Never enable during a timing run. */
struct UndoSample {
  enum Phase { Idle, Push, Inventory, Range, Barrier, Callback, ObjectCompare, Allocate,
               Chunk, Tokens, Pins, Join, Publish, Owners, Merge, Count };
  struct alignas(128) Slot {
    std::atomic<int> phase{Idle};
    unsigned hits[Count]{};
  };
  static Slot *slots()
  {
    static Slot data[128];
    return data;
  }
  static Slot *slot()
  {
    static std::atomic<unsigned> next{0};
    thread_local const unsigned index = next.fetch_add(1);
    return index < 128 ? slots() + index : nullptr;
  }
  static bool enabled()
  {
    static const bool sample = [] {
      const char *flag = std::getenv("MIXAR_UNDO_SAMPLE");
      return flag && !std::strcmp(flag, "1");
    }();
    return sample;
  }
  Slot *local = nullptr;
  int saved = Idle;
  explicit UndoSample(Phase phase)
  {
    if (enabled() && (local = slot())) {
      saved = local->phase.load(std::memory_order_relaxed);
      local->phase.store(phase, std::memory_order_relaxed);
    }
  }
  ~UndoSample()
  {
    if (local) {
      local->phase.store(saved, std::memory_order_relaxed);
    }
  }

  struct Monitor {
    static inline std::atomic_flag active = ATOMIC_FLAG_INIT;
    std::atomic<bool> done{false};
    std::thread worker;
    Monitor()
    {
      if (enabled() && !active.test_and_set()) {
        worker = std::thread([this] {
          while (!done.load(std::memory_order_relaxed)) {
            for (int i = 0; i < 128; ++i) {
              Slot &s = slots()[i];
              ++s.hits[s.phase.load(std::memory_order_relaxed)];
            }
            std::this_thread::sleep_for(std::chrono::microseconds(80));
          }
        });
      }
    }
    ~Monitor()
    {
      if (!worker.joinable()) {
        return;
      }
      done.store(true);
      worker.join();
      const char *names[] = {"idle", "push", "inventory", "range", "serial", "callback",
                             "object", "alloc", "chunk", "tokens", "pins", "join",
                             "publish", "owners", "merge"};
      for (int i = 0; i < 128; ++i) {
        Slot &s = slots()[i];
        for (int j = 1; j < Count; ++j) {
          if (s.hits[j]) {
            std::fprintf(stderr, "UNDO_SAMPLE thread=%d main=%d %s=%u\n",
                         i, &s == slot(), names[j], s.hits[j]);
            s.hits[j] = 0;
          }
        }
      }
      active.clear();
    }
  };
};
}  // namespace blender
