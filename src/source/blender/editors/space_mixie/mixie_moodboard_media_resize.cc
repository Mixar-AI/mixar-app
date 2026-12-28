/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spmixie
 * A corner drag has a single anchor and derives each frame from its start.
 * A text drag needs only its own box, even on a board full of pictures.
 */

#include "mixie_moodboard_ops_common.hh"
#include "mixie_moodboard_graph_geometry.hh"
#include "mixie_moodboard_textbox.hh"

#include "BLI_math_constants.hh"

namespace blender::ed::mixie {

static void capture_images(PointerRNA *scene, MoodboardMoveData &data)
{
  BLI_rctf_init_minmax(&data.image_bounds);
  int index = 0;
  RNA_BEGIN (scene, item, "mixie_moodboard_images") {
    const int i = index++;
    if (!RNA_boolean_get(&item, "selected") && !moodboard_item_frame_selected(scene, &item)) {
      continue;
    }
    rctf rect;
    if (moodboard_graph_media_rect(&item, &rect)) {
      const float scale = RNA_float_get(&item, "scale");
      if (scale <= 0.0f) {
        continue;
      }
      BLI_rctf_union(&data.image_bounds, &rect);
      data.min_ratio = std::max(data.min_ratio, MOODBOARD_IMAGE_MIN_SCALE / scale);
      data.max_ratio = std::min(data.max_ratio, MOODBOARD_IMAGE_MAX_SCALE / scale);
      data.images.append({i, item.data, rect, scale});
    }
  }
  RNA_END;
}

static bool same_item(PointerRNA *scene,
                      const char *name,
                      const int index,
                      const void *identity,
                      PointerRNA *item)
{
  PropertyRNA *collection = RNA_struct_find_property(scene, name);
  return collection && RNA_property_collection_lookup_int(scene, collection, index, item) &&
         item->data == identity;
}

static void apply_resize(PointerRNA *scene,
                         const MoodboardMoveData &data,
                         const float factor,
                         const bool restore)
{
  const bool note = data.element_type == MOODBOARD_ELEMENT_TEXTBOX;
  if (note || data.images.size() == 1) {
    PointerRNA item;
    if (!same_item(scene,
                   note ? "mixie_moodboard_textboxes" : "mixie_moodboard_images",
                   data.image_index,
                   data.item,
                   &item))
    {
      return;
    }
    const float w = BLI_rctf_size_x(&data.initial), h = BLI_rctf_size_y(&data.initial);
    if (w <= 0 || h <= 0) {
      return;
    }
    float width = w * factor, height = h * factor;
    if (note) {
      /* Apply the registered limits before placing the box, so the fixed corner
       * stays put even when one dimension reaches its minimum first. */
      RNA_property_float_clamp(&item, RNA_struct_find_property(&item, "width"), &width);
      RNA_property_float_clamp(&item, RNA_struct_find_property(&item, "height"), &height);
      int font = int(std::round(data.initial_font_size * factor));
      RNA_property_int_clamp(&item, RNA_struct_find_property(&item, "font_size"), &font);
      RNA_int_set(&item, "font_size", font);
    }
    else {
      const float old = data.images.first().scale;
      const float current = std::clamp(
          old * factor, MOODBOARD_IMAGE_MIN_SCALE, MOODBOARD_IMAGE_MAX_SCALE);
      width = w * (current / old);
      height = h * (current / old);
      RNA_float_set(&item, "scale", current);
    }
    rctf rect = data.initial;
    if (!restore) {
      moodboard_resize_place(data.initial, data.resize_handle, width, height, &rect);
      /* The pivot moves as the box changes size. Rotate that motion as well
       * so the opposite *visible* corner stays put. */
      const float rad = DEG2RADF(data.initial_rotation);
      const float dx = BLI_rctf_cent_x(&rect) - BLI_rctf_cent_x(&data.initial);
      const float dy = BLI_rctf_cent_y(&rect) - BLI_rctf_cent_y(&data.initial);
      BLI_rctf_translate(&rect,
                         dx * (std::cos(rad) - 1.0f) - dy * std::sin(rad),
                         dy * (std::cos(rad) - 1.0f) + dx * std::sin(rad));
    }
    if (note) {
      moodboard_textbox_place(&item, rect);
    }
    else {
      RNA_float_set(&item, "position_x", rect.xmin);
      RNA_float_set(&item, "position_y", rect.ymin);
    }
    return;
  }

  if (data.images.is_empty()) {
    return;
  }
  /* Keep the spacing and the dimensions on the same ratio at either limit. */
  const float ratio = std::clamp(factor, data.min_ratio, data.max_ratio);
  float ax, ay;
  moodboard_resize_handle_anchor(data.image_bounds, data.resize_handle, &ax, &ay);
  for (const MoodboardResizeImage &image : data.images) {
    PointerRNA item;
    if (!same_item(scene, "mixie_moodboard_images", image.index, image.item, &item)) {
      continue;
    }
    RNA_float_set(&item, "scale", image.scale * ratio);
    RNA_float_set(&item, "position_x", restore ? image.rect.xmin : ax + (image.rect.xmin - ax) * ratio);
    RNA_float_set(&item, "position_y", restore ? image.rect.ymin : ay + (image.rect.ymin - ay) * ratio);
  }
}

void moodboard_media_resize(PointerRNA *scene,
                            MoodboardMoveData &data,
                            const float mouse_x,
                            const float mouse_y)
{
  if (data.element_type == MOODBOARD_ELEMENT_IMAGE && data.images.is_empty()) {
    capture_images(scene, data);
  }
  const rctf &ref = data.images.size() > 1 ? data.image_bounds : data.initial;
  const float rad = -DEG2RADF(data.initial_rotation);
  const float cx = BLI_rctf_cent_x(&ref), cy = BLI_rctf_cent_y(&ref);
  const float dx = mouse_x - cx, dy = mouse_y - cy;
  const float x = cx + dx * std::cos(rad) - dy * std::sin(rad);
  const float y = cy + dx * std::sin(rad) + dy * std::cos(rad);
  apply_resize(scene, data, moodboard_resize_scale_factor(ref, data.resize_handle, x, y), false);
}

void moodboard_media_resize_restore(PointerRNA *scene, const MoodboardMoveData &data)
{
  apply_resize(scene, data, 1.0f, true);
}

}  // namespace blender::ed::mixie
