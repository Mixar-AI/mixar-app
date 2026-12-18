/* SPDX-FileCopyrightText: 2007 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "wm_splash_artwork.hh"

#include "DNA_userdef_types.h"

#include "BLI_listbase.hh"
#include "BLI_math_base_c.hh"
#include "BLI_path_utils.hh"
#include "BLI_utildefines.hh"

#include "BKE_appdir.hh"
#include "BKE_blender_project.hh"

#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"

#include "ED_datafiles.h"

/* Mixar ships its splash as a JPEG (a quarter of the PNG's size); upstream's
 * ED_datafiles.h declares only the PNG symbol. The loader sniffs the format. */
extern "C" {
extern int datatoc_splash_jpg_size;
extern const char datatoc_splash_jpg[];
}

#include "UI_interface.hh"
#include "UI_interface_icons.hh"
#include "UI_resources.hh"

#include "WM_api.hh"

namespace blender {

#ifndef WITH_HEADLESS
static void wm_block_splash_image_roundcorners_add(ImBuf *ibuf)
{
  uchar *rct = ibuf->byte_data_for_write();
  if (!rct) {
    return;
  }

  const bTheme *btheme = ui::theme::theme_get();
  const float roundness = btheme->tui.wcol_menu_back.roundness * UI_SCALE_FAC;
  const int size = roundness * 20;

  if (size < ibuf->x && size < ibuf->y) {
    /* Y-axis initial offset. */
    rct += 4 * (ibuf->y - size) * ibuf->x;

    for (int y = 0; y < size; y++) {
      for (int x = 0; x < size; x++, rct += 4) {
        const float pixel = 1.0 / size;
        const float u = pixel * x;
        const float v = pixel * y;
        const float distance = sqrt(u * u + v * v);

        /* Pointer offset to the alpha value of pixel. */
        /* NOTE: the left corner is flipped in the X-axis. */
        const int offset_l = 4 * (size - x - x - 1) + 3;
        const int offset_r = 4 * (ibuf->x - size) + 3;

        if (distance > 1.0) {
          rct[offset_l] = 0;
          rct[offset_r] = 0;
        }
        else {
          /* Create a single pixel wide transition for anti-aliasing.
           * Invert the distance and map its range [0, 1] to [0, pixel]. */
          const float fac = (1.0 - distance) * size;

          if (fac > 1.0) {
            continue;
          }

          const uchar alpha = unit_float_to_uchar_clamp(fac);
          rct[offset_l] = alpha;
          rct[offset_r] = alpha;
        }
      }

      /* X-axis offset to the next row. */
      rct += 4 * (ibuf->x - size);
    }
  }
}

/* Composite the Blender logo over a project splash image. */
static void wm_project_splash_logo_add(ImBuf *ibuf)
{
  /* Magic numbers match logo positioning and size in default splash image. */
  ImBuf *logo = ui::svg_icon_bitmap(ICON_BLENDER_LOGO_LARGE, ibuf->x * 0.127f, false);
  if (logo == nullptr) {
    return;
  }

  /* The monochrome logo has alpha in all channels, unpremultiply to get white with alpha. */
  IMB_unpremultiply_alpha(logo);

  /* Rows are stored bottom to top. */
  const int x = ibuf->x * 0.025f;
  const int y = ibuf->y - int(ibuf->x * 0.02f) - logo->y;
  IMB_rectblend(ibuf,
                ibuf->byte_data_for_write(),
                nullptr,
                ibuf,
                logo,
                nullptr,
                nullptr,
                nullptr,
                0.0f,
                x,
                y,
                x,
                y,
                0,
                0,
                logo->x,
                logo->y,
                IMB_BLEND_MIX,
                false);

  IMB_freeImBuf(logo);
}
#endif /* !WITH_HEADLESS */

std::string WM_project_splash_image_filepath(const Main *bmain)
{
  return BKE_blender_project_read_callback(
      bmain, [](const bke::BlenderProject *project) -> std::string {
        if (project == nullptr || project->get_splash_image_path().is_empty()) {
          return "";
        }
        return BKE_blender_project_path_resolve(project->get_splash_image_path(), *project);
      });
}

ImBuf *WM_project_splash_image_load(const StringRefNull filepath,
                                    const int width,
                                    const bool add_logo)
{
  if (filepath.is_empty() || width <= 0) {
    return nullptr;
  }

  ImBuf *ibuf = IMB_load_image_from_filepath(filepath.c_str(), ImBufFlags::ByteData);
  if (ibuf == nullptr) {
    return nullptr;
  }

  /* Convert float to byte image buffer. */
  if (ibuf->byte_data() == nullptr) {
    IMB_byte_from_float(ibuf);
    IMB_free_float_pixels(ibuf);
  }
  if (ibuf->byte_data() == nullptr || ibuf->x <= 0 || ibuf->y <= 0) {
    IMB_freeImBuf(ibuf);
    return nullptr;
  }

  /* Add an alpha channel if missing. */
  ibuf->color_mode = ImColorMode::RGBA;
  ibuf->channels = 4;

  /* Crop to 2:1 around the center. */
  const int2 size(ibuf->x, ibuf->y);
  const int2 crop_size(std::min(size.x, size.y * 2), std::max(std::min(size.y, size.x / 2), 1));
  if (crop_size != size) {
    IMB_crop(ibuf, (size - crop_size) / 2, crop_size);
  }

  /* Scale to fit specified width. */
  const int height = std::max(width / 2, 1);
  if (width != ibuf->x || height != ibuf->y) {
    IMB_scale(ibuf, width, height, IMBScaleFilter::Box, false);
  }

#ifndef WITH_HEADLESS
  if (add_logo) {
    wm_project_splash_logo_add(ibuf);
  }
#else
  UNUSED_VARS(add_logo);
#endif

  return ibuf;
}

ImBuf *wm_block_splash_image(const Main *bmain,
                             const int max_width,
                             const int min_width,
                             const int max_height)
{
  ImBuf *ibuf = nullptr;
#ifndef WITH_HEADLESS
  if (max_width <= 0 || max_height <= 0) {
    return nullptr;
  }
  ibuf = WM_project_splash_image_load(WM_project_splash_image_filepath(bmain), max_width, true);

  if (ibuf == nullptr && U.app_template[0] != '\0') {
    char splash_filepath[FILE_MAX];
    char template_directory[FILE_MAX];
    if (BKE_appdir_app_template_id_search(
            U.app_template, template_directory, sizeof(template_directory)))
    {
      BLI_path_join(splash_filepath, sizeof(splash_filepath), template_directory, "splash.png");
      ibuf = IMB_load_image_from_filepath(splash_filepath, ImBufFlags::ByteData);
    }
  }

  if (ibuf == nullptr) {
    const char *custom_splash_path = BLI_getenv("BLENDER_CUSTOM_SPLASH");
    if (custom_splash_path) {
      ibuf = IMB_load_image_from_filepath(custom_splash_path, ImBufFlags::ByteData);
    }
  }

  if (ibuf == nullptr) {
    const uchar *splash_data = reinterpret_cast<const uchar *>(datatoc_splash_jpg);
    size_t splash_data_size = datatoc_splash_jpg_size;
    ibuf = IMB_load_image_from_memory(
        splash_data, splash_data_size, ImBufFlags::ByteData, "<splash screen>");
  }

  if (ibuf) {
    ibuf->color_mode = ImColorMode::RGBA; /* The image might not have an alpha channel. */
    const SplashImageSize size = wm_splash_image_size(
        ibuf->x, ibuf->y, max_width, min_width, max_height);
    if (size.height <= 0) {
      /* Too short for even a band of the artwork. */
      IMB_freeImBuf(ibuf);
      return nullptr;
    }
    if (size.crop_height != ibuf->y) {
      /* Narrowest splash and still too short: keep a band of rows around the focus. */
      IMB_crop(ibuf, int2(0, size.crop_y), int2(ibuf->x, size.crop_height));
    }
    if (size.width != ibuf->x || size.height != ibuf->y) {
      IMB_scale(ibuf, size.width, size.height, IMBScaleFilter::Box, false);
    }

    wm_block_splash_image_roundcorners_add(ibuf);
    IMB_premultiply_alpha(ibuf);
  }

#else
  UNUSED_VARS(bmain, max_width, min_width, max_height);
#endif
  return ibuf;
}

ImBuf *wm_block_splash_banner_image(int *r_width, int *r_height, int max_width, int max_height)
{
  ImBuf *ibuf = nullptr;
  int height = 0;
  int width = max_width;
#ifndef WITH_HEADLESS

  const char *custom_splash_path = BLI_getenv("BLENDER_CUSTOM_SPLASH_BANNER");
  if (custom_splash_path) {
    ibuf = IMB_load_image_from_filepath(custom_splash_path, ImBufFlags::ByteData);
  }

  if (!ibuf) {
    return nullptr;
  }

  ibuf->color_mode = ImColorMode::RGBA; /* The image might not have an alpha channel. */

  width = ibuf->x;
  height = ibuf->y;
  if (width > 0 && height > 0 && (width > max_width || height > max_height)) {
    const float splash_ratio = max_width / float(max_height);
    const float banner_ratio = ibuf->x / float(ibuf->y);

    if (banner_ratio > splash_ratio) {
      /* The banner is wider than the splash image. */
      width = max_width;
      height = max_width / banner_ratio;
    }
    else if (banner_ratio < splash_ratio) {
      /* The banner is taller than the splash image. */
      height = max_height;
      width = max_height * banner_ratio;
    }
    else {
      width = max_width;
      height = max_height;
    }
    if (width != ibuf->x || height != ibuf->y) {
      IMB_scale(ibuf, width, height, IMBScaleFilter::Box, false);
    }
  }

  IMB_premultiply_alpha(ibuf);

#else
  UNUSED_VARS(max_height);
#endif
  *r_height = height;
  *r_width = width;
  return ibuf;
}

}  // namespace blender
