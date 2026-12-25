/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Drives the real BLI_timer.cc from several threads the way Python does: a worker
 * registers and unregisters while holding the GIL, and the main thread runs the list
 * without it but takes it inside every callback and every free function. */

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include <thread>
#include <vector>

#include "BLI_timer.hh"

using namespace blender;

#define CHECK(expr) \
  if (!(expr)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #expr); \
    abort(); \
  }

/* PyGILState_Ensure is re-entrant. */
static std::recursive_mutex gil;

struct Task {
  std::atomic<int> calls{0};
  std::atomic<int> frees{0};
  int repeats = 0;
  bool unregister_self = false;
  Task *child = nullptr;
};

static void task_free(uintptr_t /*uuid*/, void *data)
{
  std::lock_guard lock(gil);
  static_cast<Task *>(data)->frees++;
}

static double task_run(uintptr_t uuid, void *data)
{
  std::lock_guard lock(gil);
  Task *task = static_cast<Task *>(data);
  CHECK(task->frees == 0);
  const int calls = ++task->calls;
  if (task->child && calls == 1) {
    BLI_timer_register(uintptr_t(task->child), task_run, task->child, task_free, 0.0, false);
  }
  if (task->unregister_self) {
    CHECK(BLI_timer_unregister(uuid));
    CHECK(!BLI_timer_is_registered(uuid));
    /* This call still uses the data. */
    CHECK(task->frees == 0);
    return 0.0;
  }
  return calls > task->repeats ? -1.0 : 0.0;
}

static void add(Task &task)
{
  std::lock_guard lock(gil);
  BLI_timer_register(uintptr_t(&task), task_run, &task, task_free, 0.0, false);
}

int main()
{
  constexpr int threads_num = 8;
  constexpr int tasks_num = 3000;
  std::vector<std::vector<Task>> tasks(threads_num), children(threads_num);
  for (int t = 0; t < threads_num; t++) {
    tasks[t] = std::vector<Task>(tasks_num);
    children[t] = std::vector<Task>(tasks_num);
  }

  std::atomic<int> running{threads_num};
  std::vector<std::thread> threads;
  for (int t = 0; t < threads_num; t++) {
    threads.emplace_back([&, t]() {
      for (int i = 0; i < tasks_num; i++) {
        Task &task = tasks[t][i];
        task.repeats = i % 3;
        task.unregister_self = i % 5 == 0;
        task.child = i % 7 == 0 ? &children[t][i] : nullptr;
        add(task);
        if (i % 4 == 0) {
          std::lock_guard lock(gil);
          BLI_timer_unregister(uintptr_t(&task));
          CHECK(!BLI_timer_is_registered(uintptr_t(&task)));
        }
      }
      running--;
    });
  }
  while (running) {
    BLI_timer_execute();
  }
  for (std::thread &thread : threads) {
    thread.join();
  }
  for (int i = 0; i < 10; i++) {
    BLI_timer_execute();
  }

  for (int t = 0; t < threads_num; t++) {
    for (int i = 0; i < tasks_num; i++) {
      const Task &task = tasks[t][i];
      CHECK(task.frees == 1);
      if (i % 4 != 0) {
        CHECK(task.calls == (task.unregister_self ? 1 : task.repeats + 1));
      }
      if (task.child) {
        CHECK(children[t][i].frees == (task.calls ? 1 : 0));
      }
    }
  }

  /* A file load drops only the timers that are not persistent. */
  Task kept, dropped;
  BLI_timer_register(uintptr_t(&kept), task_run, &kept, task_free, 100.0, true);
  BLI_timer_register(uintptr_t(&dropped), task_run, &dropped, task_free, 100.0, false);
  BLI_timer_on_file_load();
  BLI_timer_execute();
  CHECK(BLI_timer_is_registered(uintptr_t(&kept)) && kept.frees == 0);
  CHECK(!BLI_timer_is_registered(uintptr_t(&dropped)) && dropped.frees == 1);
  BLI_timer_free();
  CHECK(kept.frees == 1);
  return 0;
}
