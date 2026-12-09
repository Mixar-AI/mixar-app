/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <algorithm>
#include <cstdint>

namespace blender {

struct ImBuf;
struct Main;

struct SplashImageSize {
  int width, height;
};

constexpr SplashImageSize wm_splash_image_size(const int width,
                                               const int height,
                                               const int max_width,
                                               const int max_height)
{
  const int64_t fit_height = std::max<int64_t>(1, int64_t(max_width) * height / width);
  if (fit_height <= max_height) {
    return {max_width, int(fit_height)};
  }
  return {int(std::max<int64_t>(1, int64_t(max_height) * width / height)), max_height};
}

ImBuf *wm_block_splash_image(const Main *bmain, int width, int max_height);
ImBuf *wm_block_splash_banner_image(int *r_width, int *r_height, int max_width, int max_height);

}  // namespace blender
