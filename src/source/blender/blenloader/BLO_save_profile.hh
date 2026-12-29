/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace blender {

/* Adjacent wall-clock intervals in a single call. Nested lines break down the
 * enclosing phase, so never add times across lines. No per-ID logging. */
class BlendSaveProfile {
  using Clock = std::chrono::steady_clock;
  const char *group_;
  Clock::time_point last_;
  struct Phase {
    const char *name;
    double ms;
  };
  Phase phases_[24];
  int count_ = 0;

 public:
  explicit BlendSaveProfile(const char *group) : group_(group)
  {
    if (!group_) {
      return;
    }
    const char *flag = std::getenv("MIXAR_SNAPSHOT_PROFILE");
    if (!flag || std::strcmp(flag, "1") != 0) {
      group_ = nullptr;
      return;
    }
    last_ = Clock::now();
  }

  void mark(const char *name)
  {
    if (group_ && count_ < 24) {
      const auto now = Clock::now();
      phases_[count_++] = {name, std::chrono::duration<double, std::milli>(now - last_).count()};
      last_ = now;
    }
  }

  ~BlendSaveProfile()
  {
    if (!group_ || !count_) {
      return;
    }
    char line[1536];
    int pos = std::snprintf(line, sizeof(line), "MIXAR_SNAPSHOT_PROFILE group=%s", group_);
    for (int i = 0; i < count_ && pos >= 0 && pos < int(sizeof(line)); i++) {
      const int n = std::snprintf(line + pos, sizeof(line) - pos,
                                  " %s_ms=%.3f", phases_[i].name, phases_[i].ms);
      if (n < 0) {
        return;
      }
      pos += n;
    }
    std::fprintf(stderr, "%s\n", line);
  }
};

}  // namespace blender
