/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cmath>
#include <cfloat>

namespace blender::draw {

/* Interval arithmetic keeps this conservative under shear, reflection and perspective.
 * Enlarge each dot product by its absolute term sum times a float rounding guard.
 * A rotated box can become looser at each step. False positives go to Blender. */
struct PickBox {
  double center[4], radius[4];

  template<class Matrix> PickBox transform(const Matrix &matrix) const
  {
    PickBox result{};
    for (int row = 0; row < 4; ++row) {
      double scale = 0;
      for (int col = 0; col < 4; ++col) {
        const double m = matrix[col][row];
        result.center[row] += m * center[col];
        result.radius[row] += std::abs(m) * radius[col];
        scale += std::abs(m) * (std::abs(center[col]) + radius[col]);
      }
      result.radius[row] += 32 * FLT_EPSILON * scale + 32 * FLT_MIN;
    }
    return result;
  }

  bool outside(double width, double height, double padding) const
  {
    for (int i = 0; i < 4; ++i) {
      if (!(std::abs(center[i]) + radius[i] < FLT_MAX)) {
        return false;
      }
    }
    /* Never divide by W or reject geometry straddling the eye plane. */
    if (center[3] <= radius[3] || width <= 0 || height <= 0) {
      return false;
    }
    const double w = center[3] + radius[3];
    return std::abs(center[0]) - radius[0] > w * (1 + 2 * padding / width) ||
           std::abs(center[1]) - radius[1] > w * (1 + 2 * padding / height);
  }
};

template<class BoundsT, class Model, class View, class Projection>
inline bool mixar_pick_miss(const BoundsT &bounds,
                            const Model &model,
                            const View &view,
                            const Projection &projection,
                            double width,
                            double height,
                            double padding,
                            bool include_origin)
{
  PickBox box{};
  box.center[3] = 1;
  for (int axis = 0; axis < 3; ++axis) {
    const double lo = bounds.min[axis], hi = bounds.max[axis];
    if (!(lo <= hi)) {
      return false;
    }
    box.center[axis] = (lo + hi) * 0.5;
    box.radius[axis] = (hi - lo) * 0.5;
  }
  auto outside = [&](const PickBox &b) {
    return b.transform(model).transform(view).transform(projection).outside(width, height, padding);
  };
  return outside(box) && (!include_origin || outside(PickBox{{0, 0, 0, 1}, {}}));
}

}  // namespace blender::draw
