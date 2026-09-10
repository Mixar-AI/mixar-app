/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BLI_mixar_task_changes.hh"
#include <atomic>
#include <thread>
#include <vector>
using namespace blender::mixar::parallel;
int main() {
  TaskChangeJournal shared;
  std::atomic<bool> done = false;
  std::thread reader([&] {
    uint64_t cursor = 0;
    while (!done) {
      auto snapshot = shared.snapshot(cursor);
      assert(snapshot.revision >= cursor);
      for (size_t i = 0; i < snapshot.size; ++i) {
        assert(snapshot.entries[i].revision > cursor &&
               snapshot.entries[i].revision <= snapshot.revision);
      }
      cursor = snapshot.revision;
      std::this_thread::yield();
    }
  });
  std::vector<std::thread> threads;
  for (int i = 0; i < 10; ++i) {
    threads.emplace_back([&, i] {
      TaskChangeScope scope(shared);
      for (int j = 0; j < 1000; ++j) {
        TaskChangeScope::record({1}, i % 2 ? GeometryChange : TransformChange);
        TaskChangeScope::record({uint64_t(i + 2)}, RelationsChange);
      }
      TaskChangeJournal nested;
      {
        TaskChangeScope other(nested);
        TaskChangeScope::record({100}, GeometryChange);
        assert(nested.snapshot().size == 1);
      }
      assert(TaskChangeScope::current() == &shared);
    });
  }
  for (auto &thread : threads) {
    thread.join();
  }
  done = true;
  reader.join();
  assert(TaskChangeScope::current() == nullptr);
  auto state = shared.snapshot();
  assert(state.size == 11 && !state.overflow);
  for (size_t i = 0; i < state.size; ++i) {
    const auto &entry = state.entries[i];
    assert(entry.flags == (entry.handle.resource == 1
                               ? GeometryChange | TransformChange
                               : RelationsChange));
  }
  assert(state.revision == 20000);
  const auto cursor = state.revision;
  assert(shared.snapshot(cursor).size == 0);
  shared.record({1}, TransformChange);
  auto first = shared.snapshot(cursor);
  assert(first.size == 1 && first.revision == cursor + 1);
  shared.record(
      {1}, GeometryChange); // Arrives after snapshot, before acknowledgment.
  shared.record({12}, RelationsChange);
  auto second = shared.snapshot(first.revision);
  assert(second.size == 2 && second.revision == cursor + 3);
  assert(shared.snapshot(second.revision).size == 0);
  assert(shared.snapshot().size ==
         12); // Final attribution survives frame reads.
  TaskChangeScope::record({900}, GeometryChange);
  assert(shared.snapshot().size == 12);
  TaskChangeJournal bounded;
  for (uint64_t i = 1; i <= 257; ++i) {
    bounded.record({i}, GeometryChange);
  }
  state = bounded.snapshot();
  assert(state.size == 256 && state.overflow);
  bounded.record({1}, TransformChange);
  assert(bounded.snapshot().entries[0].flags ==
         (GeometryChange | TransformChange));
  assert(!bounded.try_record({1}, NodeValueChange));
  assert(!TaskChangeScope::try_record({1}, NodeValueChange));
  TaskChangeJournal checked;
  {
    TaskChangeScope scope(checked);
    for (uint64_t i = 1; i <= 256; ++i) {
      assert(TaskChangeScope::try_record({i}, ShadingChange | NodeValueChange));
    }
    assert(!TaskChangeScope::try_record({257}, NodeValueChange));
    state = checked.snapshot();
    assert(state.size == 256 && state.revision == 256 && !state.overflow);
    assert(TaskChangeScope::try_record({1}, GeometryChange));
    state = checked.snapshot();
    assert(state.size == 256 && state.revision == 257 && !state.overflow);
    assert(state.entries[0].flags == (GeometryChange | ShadingChange | NodeValueChange));
  }
}
