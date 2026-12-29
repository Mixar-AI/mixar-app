/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "BLI_time.hh"
#ifdef __linux__
#  include <sys/resource.h>
#endif

namespace blender {

/* Synchronous phase boundaries. No clock reads on the disabled path.
 * Graph refresh can occur outside the operator, including on the next event. */
struct UndoProfile {
  static bool enabled()
  {
    static const bool on = [] {
      const char *env = std::getenv("MIXAR_UNDO_PROFILE");
      return env && !std::strcmp(env, "1");
    }();
    return on;
  }
#ifdef __linux__
  /* Process totals include encoder workers, rendering and unrelated
   * threads. Nested marks overlap and must not be added together. */
  rusage usage{}, thread_usage{};
  bool thread_sampled = false;
  bool sampled = false;
#endif
  double start;
  explicit UndoProfile(bool active = true)
      : start(active && enabled() ? BLI_time_now_seconds() : -1)
  {
#ifdef __linux__
    sampled = start >= 0 && getrusage(RUSAGE_SELF, &usage) == 0;
    thread_sampled = sampled && getrusage(RUSAGE_THREAD, &thread_usage) == 0;
#endif
  }
  void mark(const char *name)
  {
    if (start >= 0) {
      const double now = BLI_time_now_seconds();
      std::fprintf(stderr, "UNDO_PROFILE %s ms=%.3f\n", name, (now - start) * 1000);
#ifdef __linux__
      rusage end;
      if (sampled && getrusage(RUSAGE_SELF, &end) == 0) {
        auto ms = [](timeval t) { return 1000.0 * double(t.tv_sec) + double(t.tv_usec) / 1000; };
        rusage thread_end{};
        thread_sampled = thread_sampled && getrusage(RUSAGE_THREAD, &thread_end) == 0;
        std::fprintf(stderr,
                     "UNDO_RESOURCE phase=%s minor=%ld major=%ld voluntary=%ld involuntary=%ld "
                     "user_ms=%.3f system_ms=%.3f thread_user_ms=%.3f thread_system_ms=%.3f "
                     "thread_minor=%ld thread_voluntary=%ld thread_involuntary=%ld\n",
                     name, end.ru_minflt - usage.ru_minflt, end.ru_majflt - usage.ru_majflt,
                     end.ru_nvcsw - usage.ru_nvcsw, end.ru_nivcsw - usage.ru_nivcsw,
                     ms(end.ru_utime) - ms(usage.ru_utime), ms(end.ru_stime) - ms(usage.ru_stime),
                     thread_sampled ? ms(thread_end.ru_utime) - ms(thread_usage.ru_utime) : -1.0,
                     thread_sampled ? ms(thread_end.ru_stime) - ms(thread_usage.ru_stime) : -1.0,
                     thread_sampled ? thread_end.ru_minflt - thread_usage.ru_minflt : -1L,
                     thread_sampled ? thread_end.ru_nvcsw - thread_usage.ru_nvcsw : -1L,
                     thread_sampled ? thread_end.ru_nivcsw - thread_usage.ru_nivcsw : -1L);
        thread_usage = thread_end;
        usage = end;
      }
#endif
      start = now;
    }
  }
};
}  // namespace blender
