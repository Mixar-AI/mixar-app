# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: Apache-2.0
"""Exercise the leaf guard independently of the Cycles kernel."""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1] / "src/intern/cycles/integrator"
PREAMBLE = """
#include <cassert>
#include <chrono>
#include <thread>
#define CCL_NAMESPACE_BEGIN
#define CCL_NAMESPACE_END
"""
WINDOWS = """
#include <string>
#undef __APPLE__
#define _WIN32
using DWORD = std::thread::id;
using HANDLE = int;
using BOOL = int;
const BOOL TRUE = 1, FALSE = 0;
const int THREAD_PRIORITY_NORMAL = 0, THREAD_PRIORITY_BELOW_NORMAL = -1;
thread_local int priority = 0;
thread_local BOOL disabled = FALSE;
thread_local std::string calls, fail_once;

bool record(const std::string &call) {
  calls += call + " ";
  if (!fail_once.starts_with(call + " ")) return true;
  fail_once.erase(0, call.size() + 1);
  return false;
}
DWORD GetCurrentThreadId() { return std::this_thread::get_id(); }
HANDLE GetCurrentThread() { return 0; }
int GetThreadPriority(HANDLE) {
  return record("priority") ? priority : 0x7fffffff;
}
BOOL GetThreadPriorityBoost(HANDLE, BOOL *out) {
  if (!record("boost")) return FALSE;
  *out = disabled;
  return TRUE;
}
BOOL SetThreadPriorityBoost(HANDLE, BOOL value) {
  if (!record(value ? "disable" : "enable")) return FALSE;
  disabled = value;
  return TRUE;
}
BOOL SetThreadPriority(HANDLE, int value) {
  if (!record(value == -1 ? "lower" : "restore")) return FALSE;
  priority = value;
  return TRUE;
}
"""
EXERCISE = """
int main() {
  { CPUSamplePriority scope; }
  assert(calls.empty() && priority == 0 && !disabled);
  std::thread worker([]{
    try {
      CPUSamplePriority outer;
      assert(priority == -1 && disabled);
      { CPUSamplePriority inner; assert(priority == -1 && disabled); }
      assert(priority == -1 && disabled);
      throw 1;
    }
    catch (int) {}
    assert(priority == 0 && !disabled);
    assert(calls == "priority boost disable lower priority restore enable ");

    calls.clear();
    disabled = TRUE;
    { CPUSamplePriority scope; assert(priority == -1 && disabled); }
    assert(priority == 0 && disabled && calls == "priority boost lower restore ");

    calls.clear();
    fail_once = "lower ";
    { CPUSamplePriority scope; }
    assert(priority == 0 && disabled && calls == "priority boost lower ");

    disabled = FALSE;
    for (int initial : {-1, 1}) {
      calls.clear();
      priority = initial;
      { CPUSamplePriority scope; }
      assert(priority == initial && !disabled && calls == "priority ");
    }
    priority = 0;
    auto skipped = [](const char *failure, const char *expected) {
      calls.clear();
      fail_once = failure;
      { CPUSamplePriority scope; assert(priority == 0 && !disabled); }
      assert(priority == 0 && !disabled && calls == expected);
    };
    skipped("priority ", "priority ");
    skipped("boost ", "priority boost ");
    skipped("disable ", "priority boost disable ");
    skipped("lower ", "priority boost disable lower enable ");

    calls.clear();
    fail_once = "lower enable ";
    { CPUSamplePriority scope; }
    assert(priority == 0 && !disabled && calls == "priority boost disable lower enable enable ");

    calls.clear();
    fail_once = "restore enable ";
    { CPUSamplePriority scope; assert(priority == -1 && disabled); }
    assert(priority == 0 && !disabled);
    assert(calls == "priority boost disable lower restore restore enable enable ");
  });
  worker.join();
}
"""
MAC = """
int main() {
  std::thread worker([]{
    assert(!pthread_set_qos_class_self_np(QOS_CLASS_USER_INITIATED, 0));
    auto check = [](int expected){
      qos_class_t qos;
      int relative;
      assert(!pthread_get_qos_class_np(pthread_self(), &qos, &relative));
      assert(qos == QOS_CLASS_USER_INITIATED && relative == expected);
    };
    try {
      CPUSamplePriority outer;
      check(-2);
      { CPUSamplePriority inner; check(-2); }
      check(-2);
      throw 1;
    }
    catch (int) {}
    check(0);
  });
  worker.join();
}
"""


@pytest.mark.parametrize("platform", ["fake_win32", "mac"])
def test_thread_priority_restored(tmp_path, platform):
    compiler = shutil.which("c++")
    if not compiler or sys.platform == "win32" or (platform == "mac" and sys.platform != "darwin"):
        pytest.skip("requires standalone C++ and target SDK")
    header = (ROOT / "cpu_sample_priority.h").read_text()
    if platform == "fake_win32":
        code = WINDOWS + header.replace('#  include "util/windows.h"', '') + EXERCISE
    else:
        code = header + MAC
    unit = tmp_path / "scope.cc"
    unit.write_text(PREAMBLE + code)
    exe = tmp_path / "scope"
    subprocess.run([compiler, "-std=c++20", "-pthread", str(unit), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True, timeout=5)


def test_scope_stays_in_cpu_sampling():
    work = (ROOT / "path_trace_work_cpu.cpp").read_text()
    samples = work.split("void PathTraceWorkCPU::render_samples(")[1].split(
        "void PathTraceWorkCPU::render_samples_full_pipeline(")[0]
    assert samples.count("CPUSamplePriority") == work.count("CPUSamplePriority") == 1
    assert samples.index("local_arena.execute") < samples.index("if (interactive_cpu)")
    assert samples.index("parallel_for(Range") < samples.index("CPUSamplePriority") < samples.index("render_pixel(i)")
    path = (ROOT / "path_trace.cpp").read_text()
    assert "!device_->headless && device_->info.type == DEVICE_CPU" in path
    assert "device_->info.multi_devices.empty()" in path


def test_macos_nested_tbb_arenas(tmp_path):
    """Both the calling session and borrowed workers leave each range restored."""
    import os
    upstream = Path(os.environ.get("MIXAR_UPSTREAM_DIR", ROOT.parents[3] / "upstream"))
    tbb = upstream / "lib/macos_arm64/tbb"
    if sys.platform != "darwin" or not (tbb / "lib/libtbb.dylib").exists():
        pytest.skip("requires the pinned macOS TBB library")
    unit = tmp_path / "arena.cc"
    unit.write_text(PREAMBLE + r'''
#include "cpu_sample_priority.h"
#include <tbb/task_arena.h>
#include <tbb/parallel_for.h>
#include <atomic>
#include <utility>

auto requested() {
  qos_class_t qos;
  int relative;
  assert(!pthread_get_qos_class_np(pthread_self(), &qos, &relative));
  return std::make_pair(qos, relative);
}
int main() {
  const auto main_qos = requested();
  { CPUSamplePriority scope; assert(main_qos == requested()); }
  std::thread session([]{
    assert(!pthread_set_qos_class_self_np(QOS_CLASS_USER_INITIATED, 0));
    const auto id = std::this_thread::get_id();
    const auto initial = requested();
    std::atomic<int> changed{0}, borrowed{0};
    tbb::task_arena outer(2), inner(4);
    outer.execute([&]{
      inner.execute([&]{
        tbb::parallel_for(0, 128, [&](int){
          const auto prior = requested();
          {
            CPUSamplePriority scope;
            const auto inside = requested();
            if (prior.first != QOS_CLASS_UNSPECIFIED && prior.second == 0) {
              assert(inside.first == prior.first && inside.second == -2);
              ++changed;
              if (id != std::this_thread::get_id()) ++borrowed;
            } else {
              assert(inside == prior);
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
          }
          assert(requested() == prior);
        });
      });
      assert(requested() == initial);
    });
    assert(changed > 0 && requested() == initial);
    if (tbb::this_task_arena::max_concurrency() > 1) assert(borrowed > 0);
  });
  session.join();
}
''')
    exe = tmp_path / "arena"
    subprocess.run(["c++", "-std=c++20", "-I", str(ROOT), "-I", str(tbb / "include"),
                    "-L", str(tbb / "lib"), f"-Wl,-rpath,{tbb / 'lib'}", "-ltbb",
                    str(unit), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], timeout=10, check=True)
