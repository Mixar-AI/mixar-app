/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** Arrow paging maths for the node-template strip. Standard library only, so
 * tests/moodboard/test_template_strip_paging.py runs it without a build. */

#include <algorithm>
#include <utility>
#include <vector>

namespace blender::ed::mixie {

/** Region-pixel strip geometry. `edges` are button x-extents at scroll 0. */
struct TemplateStripPaging {
  float strip_xmin = 0.0f;
  float strip_xmax = 0.0f;
  float arrow_w = 0.0f;
  float gap = 0.0f;
  float fade_w = 0.0f;
  float scroll = 0.0f;
  float scroll_max = 0.0f;
  std::vector<std::pair<float, float>> edges;
};

/** An arrow shows unless the strip sits at that end. */
inline bool template_strip_prev_shows(const float scroll)
{
  return scroll > 0.5f;
}

inline bool template_strip_next_shows(const float scroll, const float scroll_max)
{
  return scroll < scroll_max - 0.5f;
}

/**
 * The scroll that brings the next button cut by the arrows into full view.
 *
 * "Cut" is measured against the arrows showing now (at the start there is no
 * back arrow, at the end no forward one): a button that is fully drawn, even
 * under the edge fade, is not the one to page to. The cut button then lands
 * clear of the arrow and fade that will show on the side it arrives at.
 */
inline float template_strip_page_target(const TemplateStripPaging &s, const int direction)
{
  const float arrow = s.arrow_w + s.gap;
  const float view_l = s.strip_xmin + (template_strip_prev_shows(s.scroll) ? arrow : 0.0f);
  const float view_r = s.strip_xmax -
                       (template_strip_next_shows(s.scroll, s.scroll_max) ? arrow : 0.0f);
  /* After a forward page the back arrow shows; after a back page the forward one. */
  const float left = s.strip_xmin + arrow + s.fade_w;
  const float right = s.strip_xmax - arrow - s.fade_w;
  const float page = std::max(right - left, s.arrow_w);
  float target = s.scroll + float(direction) * page;
  if (direction > 0) {
    for (const auto &[a, b] : s.edges) {
      if (b - s.scroll > view_r + 1.0f) {
        if (a - left > s.scroll + 1.0f) {
          target = a - left;
        }
        break;
      }
    }
  }
  else {
    for (auto it = s.edges.rbegin(); it != s.edges.rend(); ++it) {
      if (it->first - s.scroll < view_l - 1.0f) {
        if (it->second - right < s.scroll - 1.0f) {
          target = it->second - right;
        }
        break;
      }
    }
  }
  return std::clamp(target, 0.0f, s.scroll_max);
}

}  // namespace blender::ed::mixie
