# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""`bpy.app.timers.register()` is safe from a worker thread.

Compiles the shipped `BLI_timer.cc` against small stand-ins for the list, clock
and allocator headers and drives it from several threads, under ThreadSanitizer
where the compiler has it. Upstream's file fails this test.
"""

from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "src/source/blender/blenlib/intern/BLI_timer.cc"
DRIVER = ROOT / "tests/native/timer_threads.cc"

STUBS = {
    "BLI_timer.hh": """
#pragma once
#include <cstdint>
namespace blender {
using BLI_timer_func = double (*)(uintptr_t uuid, void *user_data);
using BLI_timer_data_free = void (*)(uintptr_t uuid, void *user_data);
void BLI_timer_register(uintptr_t uuid, BLI_timer_func func, void *user_data,
                        BLI_timer_data_free user_data_free, double first_interval, bool persistent);
bool BLI_timer_is_registered(uintptr_t uuid);
bool BLI_timer_unregister(uintptr_t uuid);
void BLI_timer_execute();
void BLI_timer_free();
void BLI_timer_on_file_load();
}
""",
    "BLI_listbase.hh": """
#pragma once
namespace blender {
template<typename T> struct ListBaseT {
  T *first_, *last_;
  T *first() const { return first_; }
  struct Iterator {
    T *item;
    T &operator*() const { return *item; }
    Iterator &operator++() { item = item->next; return *this; }
    bool operator!=(const Iterator &other) const { return item != other.item; }
  };
  Iterator begin() const { return {first_}; }
  Iterator end() const { return {nullptr}; }
};
template<typename T> void BLI_addtail(ListBaseT<T> *list, T *item)
{
  item->next = nullptr;
  item->prev = list->last_;
  (list->last_ ? list->last_->next : list->first_) = item;
  list->last_ = item;
}
template<typename T> void BLI_remlink(ListBaseT<T> *list, T *item)
{
  (item->next ? item->next->prev : list->last_) = item->prev;
  (item->prev ? item->prev->next : list->first_) = item->next;
}
template<typename T> void BLI_freelinkN(ListBaseT<T> *list, T *item)
{
  BLI_remlink(list, item);
  delete item;
}
}
""",
    "BLI_mutex.hh": "#pragma once\n#include <mutex>\nnamespace blender { using Mutex = std::mutex; }\n",
    "BLI_time.hh": """
#pragma once
#include <chrono>
inline double BLI_time_now_seconds()
{
  return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}
""",
    "MEM_guardedalloc.h": """
#pragma once
namespace blender { template<typename T> T *MEM_new_zeroed(const char *) { return new T(); } }
""",
}


def test_worker_threads_register_while_the_main_thread_runs_timers(tmp_path):
    compiler = shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("requires a C++ compiler")
    for name, text in STUBS.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    binary = tmp_path / "timers"
    command = [compiler, "-std=c++20", "-O1", "-g", "-pthread", "-I", str(tmp_path),
               str(OVERLAY), str(DRIVER), "-o", str(binary)]
    sanitized = subprocess.run([*command, "-fsanitize=thread"], capture_output=True)
    if sanitized.returncode:
        subprocess.run(command, check=True, capture_output=True, text=True)
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-4000:]


def test_callbacks_and_frees_run_without_the_mutex():
    """Both take the GIL, which a thread waiting for the mutex may hold."""
    src = OVERLAY.read_text(encoding="utf-8")
    execute = src.split("static void execute_functions_if_necessary()", 1)[1].split("\n}", 1)[0]
    assert (execute.index("lock.unlock()") < execute.index("timed_func.func(")
            < execute.index("lock.lock()"))
    unregister = src.split("bool BLI_timer_unregister(", 1)[1].split("\n}", 1)[0]
    assert unregister.index("\n  }\n") < unregister.index("clear_user_data(")
    remove = src.split("static void remove_tagged_functions()", 1)[1].split("\n}", 1)[0]
    assert remove.index("\n  }\n") < remove.index("clear_user_data(")
