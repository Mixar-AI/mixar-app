/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <chrono>
#include <cstdio>
#include <cstdlib>

struct FixtureClock {
  using Clock = std::chrono::steady_clock;
  Clock::time_point start = Clock::now();
  void mark(const char *phase)
  {
    const auto now = Clock::now();
    if (std::getenv("MIXAR_UNDO_PROFILE")) {
      std::fprintf(stderr,
                   "UNDO_PROFILE fixture_%s ms=%.3f\n",
                   phase,
                   std::chrono::duration<double, std::milli>(now - start).count());
    }
    start = Clock::now();
  }
};
