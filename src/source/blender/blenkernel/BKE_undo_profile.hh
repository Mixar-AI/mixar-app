/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "BLI_time.hh"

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
  double start;
  explicit UndoProfile(bool active = true)
      : start(active && enabled() ? BLI_time_now_seconds() : -1)
  {
  }
  void mark(const char *name)
  {
    if (start >= 0) {
      const double now = BLI_time_now_seconds();
      std::fprintf(stderr, "UNDO_PROFILE %s ms=%.3f\n", name, (now - start) * 1000);
      start = now;
    }
  }
};
}  // namespace blender
