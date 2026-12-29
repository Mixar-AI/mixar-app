/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender::ed::outliner {

/* Match all_open's preorder without depending on coordinates from the last
 * redraw. The caller discards y after this pass. Leave a guard row each
 * side for outlines and drag insertion markers. */
template<class Tree, class Open, class Paint>
bool mixar_highlight_rows(const Tree &tree,
                          int &y,
                          int height,
                          float ymin,
                          float ymax,
                          const Open &open,
                          const Paint &paint)
{
  for (const auto &row : tree) {
    if (y + 2 * height < ymin) {
      return false;
    }
    if (y <= ymax + height) {
      paint(&row, y);
    }
    y -= height;
    if (open(row) &&
        !mixar_highlight_rows(row.subtree, y, height, ymin, ymax, open, paint))
    {
      return false;
    }
  }
  return true;
}

}  // namespace blender::ed::outliner
