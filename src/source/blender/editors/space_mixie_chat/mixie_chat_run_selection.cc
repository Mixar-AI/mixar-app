/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

#include <algorithm>
#include <cmath>
#include <cstring>

#include "BLF_api.hh"
#include "GPU_immediate.hh"
#include "GPU_state.hh"

#include "mixie_chat_intern.hh"

namespace blender {

/* The caller has set the exact font, size and style used to draw this run. */
void ChatRunSelection::visit(const rctf &bounds, const char *text, int begin, int length,
                             int font, float left, float width, float top, float height)
{
  if (start == end) {
    if (y > top || y <= top - height) {
      return;
    }
    const float local_x = std::clamp(x - left, 0.0f, width);
    const float distance = std::abs(x - left - local_x);
    if (nearest < 0 || distance < nearest) {
      nearest = distance;
      offset = begin + int(BLF_str_offset_from_cursor_position(font, text, length, int(local_x)));
      if (x >= left + width) {
        offset = begin + length;
      }
    }
    return;
  }

  const int first = std::clamp(start - begin, 0, length);
  const int last = std::clamp(end - begin, 0, length);
  if (first >= last) {
    return;
  }
  const float x0 = std::max(bounds.xmin, left + BLF_width(font, text, first));
  const float x1 = std::min(bounds.xmax, left + BLF_width(font, text, last));
  if (x1 > x0) {
    const GPUBlend previous = GPU_blend_get();
    GPU_blend(GPU_BLEND_ALPHA);
    GPUVertFormat *format = immVertexFormat();
    uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
    immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
    immUniformColor4f(0.3f, 0.5f, 0.8f, 0.4f);
    immRectf(pos, x0, std::max(bounds.ymin, top - height), x1, top);
    immUnbindProgram();
    GPU_blend(previous);
  }
}

void chat_ui_select_unit(const MarkdownSegHit &hit, const char *text, ChatRunSelection &selection)
{
  if (hit.layout == MarkdownTextLayout::ListItem) {
    chat_ui_rich_text(text, &hit.text_rect, hit.font_size, 0, nullptr, 1.0f,
                      /*do_draw=*/false, nullptr, &selection);
    return;
  }

  const int font = BLF_default();
  BLF_size(font, hit.font_size);
  const bool bold = hit.layout == MarkdownTextLayout::HeaderCell;
  if (bold) {
    BLF_enable(font, BLF_BOLD);
  }
  const int len = int(strlen(text));
  selection.visit(hit.text_rect, text, 0, len, font, hit.text_rect.xmin,
                  BLF_width(font, text, len), hit.text_rect.ymax, BLI_rctf_size_y(&hit.text_rect));
  if (bold) {
    BLF_disable(font, BLF_BOLD);
  }
}

}  // namespace blender
