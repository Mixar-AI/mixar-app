/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <algorithm>
#include <cstdint>

namespace blender {

struct ImBuf;
struct Main;

/**
 * How the splash artwork fills the space above the menu: the size it is scaled to, which is
 * also the splash's width, and the band of source rows it keeps (`crop_y` counted from the
 * bottom row, as #ImBuf stores them, `crop_height` rows tall). A zero height means no artwork.
 */
struct SplashImageSize {
  int width, height;
  int crop_y, crop_height;
};

/**
 * A crop never keeps less than this share of the artwork's rows (on the Mixar artwork, the band
 * from the logo to the orb); a window too short for it shows no artwork.
 */
constexpr int SPLASH_IMAGE_MIN_VISIBLE_PERCENT = 75;
/**
 * The row (as a percentage from the top) a crop stays centred on. The Mixar artwork's logo
 * sits near the top and the orb below the middle; this keeps the band between them.
 */
constexpr int SPLASH_IMAGE_FOCUS_PERCENT = 42;

/**
 * Fit a `width` x `height` image above the splash menu, at most `max_width` wide and
 * `max_height` tall. The result's width is the splash's width, so the artwork always spans it:
 * - Room for the whole image at `max_width`: that.
 * - A shorter window: the whole image at the height that fits, and the splash narrows with it,
 *   down to `min_width` (the narrowest the menu stays legible).
 * - Shorter still: `min_width` wide, keeping a band of rows around the focus row.
 */
constexpr SplashImageSize wm_splash_image_size(const int width,
                                               const int height,
                                               const int max_width,
                                               const int min_width,
                                               const int max_height)
{
  if (width <= 0 || height <= 0 || max_width <= 0 || max_height <= 0) {
    return {std::max(max_width, 0), 0, 0, 0};
  }
  const int64_t fit_height = std::max<int64_t>(1, int64_t(max_width) * height / width);
  if (fit_height <= max_height) {
    return {max_width, int(fit_height), 0, height};
  }

  const int64_t narrow_width = std::clamp<int64_t>(min_width, 1, max_width);
  const int64_t fit_width = int64_t(max_height) * width / height;
  if (fit_width >= narrow_width) {
    return {int(fit_width), max_height, 0, height};
  }

  /* Source rows that fill `narrow_width` x `max_height`. */
  const int64_t crop_height = std::clamp<int64_t>(
      int64_t(max_height) * width / narrow_width, 1, height);
  if (crop_height * 100 < int64_t(height) * SPLASH_IMAGE_MIN_VISIBLE_PERCENT) {
    return {max_width, 0, 0, 0};
  }
  const int64_t focus_from_top = int64_t(height) * SPLASH_IMAGE_FOCUS_PERCENT / 100;
  const int64_t crop_top = std::clamp<int64_t>(
      focus_from_top - crop_height / 2, 0, height - crop_height);
  return {int(narrow_width),
          max_height,
          int(height - crop_top - crop_height),
          int(crop_height)};
}

/**
 * The splash artwork sized by #wm_splash_image_size, or null when there is none or no room for
 * it. Its width is the width the splash must take.
 */
ImBuf *wm_block_splash_image(const Main *bmain, int max_width, int min_width, int max_height);
ImBuf *wm_block_splash_banner_image(int *r_width, int *r_height, int max_width, int max_height);

}  // namespace blender
