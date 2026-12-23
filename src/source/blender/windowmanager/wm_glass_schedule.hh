/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender {

/* Main-thread only. Consume before querying native windows so events delivered
 * by a nested dispatch remain pending. Host pixel damage is tracked separately. */
struct GlassSchedule {
  bool dirty = true;
  bool check_mapping = false;
  double next_check = 0;

  template<class Clock> bool take(Clock clock)
  {
    if (!dirty && (!check_mapping || clock() < next_check)) {
      return false;
    }
    dirty = false;
    check_mapping = false;
    return true;
  }

  void check_again(double now)
  {
    /* An external mapping or owner change may lack a GHOST event. */
    check_mapping = true;
    next_check = now + 2.0;
  }
};

}  // namespace blender
