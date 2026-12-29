/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

#include "mixie_moodboard_textbox.hh"

#include <algorithm>
#include <cmath>

#include "BLF_api.hh"
#include "BLI_math_constants.hh"
#include "RNA_access.hh"

#include "../interface/interface_mixar_multiline.hh"

namespace blender::ed::mixie {

TextboxLayout::TextboxLayout(PointerRNA *item, const char *text)
    : bold_(RNA_boolean_get(item, "bold")),
      italic_(RNA_boolean_get(item, "italic")),
      align_(RNA_enum_get(item, "align")),
      width_(RNA_float_get(item, "width")),
      font(BLF_default())
{
  if (bold_) {
    BLF_enable(font, BLF_BOLD);
  }
  if (italic_) {
    BLF_enable(font, BLF_ITALIC);
  }
  const int size = RNA_int_get(item, "font_size");
  /* Scale the margin with the letters so a corner drag keeps the line breaks. */
  padding_ = std::min(width_ * 0.1f, size * (10.0f / 48.0f));
  const int wrap = std::max(1, int(width_ - 2.0f * padding_));
  BLF_size(font, std::min(size, wrap));
  ascent = float(BLF_ascender(font));
  line_height = float(std::max(BLF_height_max(font), BLF_ascender(font) - BLF_descender(font)));
  lines = ui::mixar_multiline_wrap(font, text, wrap, starts);
}

TextboxLayout::~TextboxLayout()
{
  if (italic_) {
    BLF_disable(font, BLF_ITALIC);
  }
  if (bold_) {
    BLF_disable(font, BLF_BOLD);
  }
}

float TextboxLayout::height() const
{
  return std::ceil(2.0f * padding_ + line_height * lines.size());
}

float TextboxLayout::fit_offset(const float scale) const
{
  const float remaining = width_ * (1.0f - scale);
  return align_ == 0 ? 0.0f : align_ == 1 ? remaining * 0.5f : remaining;
}

float TextboxLayout::left(const int row) const
{
  if (align_ == 0) {
    return padding_;
  }
  const StringRef line = lines[row];
  const float remaining = width_ - BLF_width(font, line.data(), line.size());
  return align_ == 1 ? remaining * 0.5f : remaining - padding_;
}

float TextboxLayout::top(const int row) const
{
  return padding_ + float(row) * line_height;
}

int TextboxLayout::row_of(const int offset) const
{
  return std::max(0, int(std::upper_bound(starts.begin(), starts.end(), offset) - starts.begin()) - 1);
}

int TextboxLayout::cursor_x(const int row, const int offset, const int thickness) const
{
  const StringRef line = lines[row];
  const int pos = std::clamp(offset - starts[row], 0, int(line.size()));
  return BLF_str_offset_to_cursor(font, line.data(), line.size(), pos, thickness);
}

int TextboxLayout::hit(const int row, const float x) const
{
  const StringRef line = lines[row];
  const int offset = int(BLF_str_offset_from_cursor_position(
      font, line.data(), line.size(), int(std::round(x - left(row)))));
  return starts[row] + std::clamp(offset, 0, int(line.size()));
}

int TextboxLayout::hit(const float x, const float from_top) const
{
  const int row = std::clamp(int((from_top - padding_) / line_height), 0, int(lines.size()) - 1);
  return hit(row, x);
}

rctf moodboard_textbox_rect(PointerRNA *item)
{
  const float x = RNA_float_get(item, "position_x");
  const float y = RNA_float_get(item, "position_y");
  return {x, x + RNA_float_get(item, "width"), y, y + RNA_float_get(item, "height")};
}

void moodboard_textbox_place(PointerRNA *item, const rctf &rect)
{
  RNA_float_set(item, "position_x", rect.xmin);
  RNA_float_set(item, "position_y", rect.ymin);
  RNA_float_set(item, "width", BLI_rctf_size_x(&rect));
  RNA_float_set(item, "height", BLI_rctf_size_y(&rect));
}

void moodboard_textbox_fit(PointerRNA *item, const char *text, const rctf &initial)
{
  /* Grow from the original top edge, including at a nonzero rotation. Erasing
   * the last wrapped line can give space back, but never shrink a manual box. */
  const TextboxLayout layout(item, text);
  const float extra = std::max(0.0f, layout.height() - BLI_rctf_size_y(&initial));
  const float angle = DEG2RADF(RNA_float_get(item, "rotation"));
  rctf rect = initial;
  rect.ymin -= extra;
  BLI_rctf_translate(&rect, 0.5f * extra * std::sin(angle), 0.5f * extra * (1.0f - std::cos(angle)));
  moodboard_textbox_place(item, rect);
}

}  // namespace blender::ed::mixie
