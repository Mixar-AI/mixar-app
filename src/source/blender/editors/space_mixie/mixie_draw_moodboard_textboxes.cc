/* SPDX-FileCopyrightText: 2025 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spmixie
 * \brief Moodboard textbox drawing for Mixie space
 */

#include "mixie_draw_moodboard_intern.hh"
#include "mixie_moodboard_graph_geometry.hh"
#include "mixie_moodboard_textbox.hh"

#include "BLI_math_color_c.hh"
#include "UI_mixar_tokens.hh"

namespace blender::ed::mixie {

/* -------------------------------------------------------------------- */
/** \name Moodboard Text Boxes Drawing
 * \{ */

static void draw_text(View2D *v2d,
                      PointerRNA *item,
                      const char *text,
                      const float x,
                      const float top,
                      const float height,
                      const float color[4],
                      const TextboxEdit *edit)
{
  const TextboxLayout layout(item, text);
  const float zoom = std::max(0.001f, ui::view2d_scale_get_x(v2d));
  const float pixel = 1.0f / zoom;
  /* A legacy or manually shortened box can predate auto-fit. Keep all its
   * lines visible without changing any saved geometry in the draw pass. */
  const float fit = std::min(1.0f, height / layout.height());
  GPU_matrix_push();
  GPU_matrix_translate_2f(x + layout.fit_offset(fit), top);
  GPU_matrix_scale_2f(fit, fit);

  if (edit) {
    const int first = std::min(edit->anchor, edit->cursor);
    const int last = std::max(edit->anchor, edit->cursor);
    const auto &theme = ui::mixar_tokens::mixar_zen();
    const uint pos = GPU_vertformat_attr_add(
        immVertexFormat(), "pos", gpu::VertAttrType::SFLOAT_32_32);
    GPU_blend(GPU_BLEND_ALPHA);
    immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
    if (first == last) {
      const int row = layout.row_of(first);
      const float left = layout.left(row) + layout.cursor_x(row, first);
      const float y = -layout.top(row);
      immUniformColor4fv(theme.strong);
      immRectf(pos, left, y - layout.line_height, left + 1.5f * pixel / fit, y);
    }
    else {
      immUniformColor4f(theme.focus[0], theme.focus[1], theme.focus[2], 0.65f);
      for (const int row : layout.lines.index_range()) {
        const StringRef line = layout.lines[row];
        const int start = layout.starts[row];
        const int a = std::max(first, start);
        const int b = std::min(last, start + int(line.size()));
        if (a >= b) {
          continue;
        }
        const float left = layout.left(row);
        const float y = -layout.top(row);
        for (const Bounds<int> &span : BLF_str_selection_boxes(
                 layout.font, line.data(), line.size(), a - start, b - a))
        {
          immRectf(pos, left + span.min, y - layout.line_height, left + span.max, y);
        }
      }
    }
    immUnbindProgram();
    GPU_blend(GPU_BLEND_NONE);
  }

  BLF_color4fv(layout.font, color);
  for (const int row : layout.lines.index_range()) {
    const StringRef line = layout.lines[row];
    if (line.is_empty()) {
      continue;
    }
    BLF_position(layout.font, layout.left(row), -layout.top(row) - layout.ascent, 0.0f);
    BLF_draw(layout.font, line.data(), line.size());
  }
  GPU_matrix_pop();
}

void mixie_draw_moodboard_textboxes(const bContext *C, View2D *v2d)
{
  Scene *scene = CTX_data_scene(C);
  PointerRNA scene_ptr = RNA_id_pointer_create(&scene->id);
  PropertyRNA *prop = RNA_struct_find_property(&scene_ptr, "mixie_moodboard_textboxes");

  if (!prop) {
    return;
  }

  /* Pre-allocated buffer for text content to avoid malloc/free per textbox per frame.
   * 4KB should be sufficient for moodboard text. */
  char text_buffer[4096];
  const TextboxEdit *edit = moodboard_textbox_edit(C);

  /* Draw each text box at its position */
  CollectionPropertyIterator iter{};
  RNA_property_collection_begin(&scene_ptr, prop, &iter);

  /* Initialize property cache from first item */
  if (iter.valid) {
    init_textbox_property_cache(&iter.ptr);
  }

  while (iter.valid) {
    PointerRNA itemptr = iter.ptr;

    /* Use cached property pointers for faster access */
    if (g_tb_props.text && g_tb_props.position_x && g_tb_props.position_y && g_tb_props.width &&
        g_tb_props.height)
    {
      float pos_x = RNA_property_float_get(&itemptr, g_tb_props.position_x);
      float pos_y = RNA_property_float_get(&itemptr, g_tb_props.position_y);
      float width = RNA_property_float_get(&itemptr, g_tb_props.width);
      float height = RNA_property_float_get(&itemptr, g_tb_props.height);

      const float rotation = g_tb_props.rotation ?
                                 RNA_property_float_get(&itemptr, g_tb_props.rotation) :
                                 0.0f;
      const rctf bounds = moodboard_rotated_bounds(
          {pos_x, pos_x + width, pos_y, pos_y + height}, rotation);
      if (!BLI_rctf_isect(&v2d->cur, &bounds, nullptr)) {
        RNA_property_collection_next(&iter);
        continue;
      }

      mixie_rna_property_string_get_clamped(
          &itemptr, g_tb_props.text, text_buffer, sizeof(text_buffer));

      /* Get colors */
      float text_color[4] = {1.0f, 1.0f, 1.0f, 1.0f};
      float bg_color[4] = {0.0f, 0.0f, 0.0f, 0.5f};

      if (g_tb_props.text_color) {
        RNA_property_float_get_array(&itemptr, g_tb_props.text_color, text_color);
      }
      if (g_tb_props.background_color) {
        RNA_property_float_get_array(&itemptr, g_tb_props.background_color, bg_color);
      }

      /* The colour picker stores linear RGB. The 2D canvas takes display RGB. */
      linearrgb_to_srgb_v3_v3(text_color, text_color);
      linearrgb_to_srgb_v3_v3(bg_color, bg_color);

      GPU_matrix_push();

      /* Apply rotation around center */
      const float center_x = pos_x + width / 2.0f;
      const float center_y = pos_y + height / 2.0f;

      if (rotation != 0.0f) {
        GPU_matrix_translate_2f(center_x, center_y);
        GPU_matrix_rotate_2d(rotation);
        GPU_matrix_translate_2f(-center_x, -center_y);
      }

      /* Draw background rectangle */
      if (bg_color[3] > 0.0f) {
        GPUVertFormat *format = immVertexFormat();
        uint pos = GPU_vertformat_attr_add(
            format, "pos", blender::gpu::VertAttrType::SFLOAT_32_32);

        immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
        immUniformColor4fv(bg_color);

        GPU_blend(GPU_BLEND_ALPHA);

        immBegin(GPU_PRIM_TRI_FAN, 4);
        immVertex2f(pos, pos_x, pos_y);
        immVertex2f(pos, pos_x + width, pos_y);
        immVertex2f(pos, pos_x + width, pos_y + height);
        immVertex2f(pos, pos_x, pos_y + height);
        immEnd();

        immUnbindProgram();
        GPU_blend(GPU_BLEND_NONE);
      }

      const bool editing = edit && edit->scene_uid == scene->id.session_uid &&
                           edit->item == itemptr.data;
      if (text_buffer[0] || editing) {
        draw_text(v2d, &itemptr, text_buffer, pos_x, pos_y + height, height, text_color,
                  editing ? edit : nullptr);
      }

      /* Draw selection overlay if selected */
      bool is_selected = g_tb_props.selected ?
                             RNA_property_boolean_get(&itemptr, g_tb_props.selected) :
                             false;

      if (is_selected) {
        mixie_draw_moodboard_selection_overlay(v2d, pos_x, pos_y, width, height);
      }

      GPU_matrix_pop();
    }

    RNA_property_collection_next(&iter);
  }

  RNA_property_collection_end(&iter);
}

/** \} */

}  // namespace blender::ed::mixie
