/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <algorithm>

namespace blender {
struct AgentBubbleSize {
  int width;
  int height;
};
/* Logical OS units, before backing-pixel conversion. Keep the tab strip,
 * status pill, and viewport margins inside the host on smaller displays. */
inline AgentBubbleSize agent_bubble_fit_size(AgentBubbleSize desired, AgentBubbleSize host)
{
  if (host.width <= 0 || host.height <= 0) {
    return desired;
  }
  const int available_width = std::max(1, host.width - 48);
  const int available_height = std::max(1, host.height - 112);
  desired.width = std::min(desired.width, available_width);
  desired.height = std::min(desired.height, available_height);
  /* Chrome is width-relative. Keep its minimum aspect ratio drawable when
   * an unusually short host would otherwise clip away the composer. */
  desired.width = std::min(desired.width, desired.height * 3);
  return desired;
}

/* Only undo the extra height we added for Rules or History. Remember the
 * fitted height in logical units so a manual resize always wins. */
struct AgentBubbleOverlaySize {
  bool visible = false;
  int saved_height = 0;
  int expanded_height = 0;

  int request(const bool conversation, const bool open, const int height, const int floor)
  {
    if (conversation) {
      *this = {};
      return height < floor ? floor : 0;
    }
    visible = open;
    if (!open) {
      return saved_height ? std::max(saved_height, floor) : 0;
    }
    if (height < floor) {
      saved_height = height;
      expanded_height = floor;
      return floor;
    }
    /* Reopening before the close notifier runs cancels that restore. */
    if (height != expanded_height) {
      saved_height = 0;
    }
    return 0;
  }

  int apply(const int target, const int height)
  {
    if (!visible && saved_height) {
      const bool restore = height == expanded_height;
      *this = {};
      return restore ? target : height;
    }
    return std::max(target, height);
  }
};
}  // namespace blender
