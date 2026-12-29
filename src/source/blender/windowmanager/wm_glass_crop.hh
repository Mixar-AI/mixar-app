/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <algorithm>
#include <cmath>

namespace blender {

/* Half-open framebuffer coordinates. Keep the blur halo even for small pills.
 * Snap the bounds to reduce allocation churn during motion. */
struct GlassCrop {
  int x = 0, y = 0, right = 0, top = 0;
  int width() const { return right - x; }
  int height() const { return top - y; }
  bool valid() const { return width() >= 4 && height() >= 4; }
  bool operator==(const GlassCrop &other) const
  {
    return x == other.x && y == other.y && right == other.right && top == other.top;
  }
  bool intersects(int xmin, int ymin, int xmax, int ymax) const
  {
    return xmin < right && xmax >= x && ymin < top && ymax >= y;
  }
  float u(float px) const { return (px - x) / width(); }
  float v(float py) const { return (py - y) / height(); }

  template<typename Rect>
  void include(const Rect &host, const Rect &child, int w, int h)
  {
    if (host.getWidth() <= 0 || host.getHeight() <= 0 || w < 4 || h < 4) {
      return;
    }
    const double sx = double(w) / host.getWidth(), sy = double(h) / host.getHeight();
    const double l = (child.l_ - host.l_) * sx, r = (child.r_ - host.l_) * sx;
    const double b = (host.b_ - child.b_) * sy, t = (host.b_ - child.t_) * sy;
    if (l >= w || b >= h || r <= 0 || t <= 0) {
      return;
    }
    const auto lower = [](double p) { return int(std::max(0.0, std::floor((p - 48) / 32) * 32)); };
    const auto upper = [](double p, int cap) {
      return int(std::min(double(cap), std::ceil((p + 48) / 32) * 32));
    };
    const bool first = !valid();
    x = first ? lower(l) : std::min(x, lower(l));
    y = !first ? std::min(y, lower(b)) : lower(b);
    right = std::max(right, upper(r, w));
    top = std::max(top, upper(t, h));
  }
};

}  // namespace blender
