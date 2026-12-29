/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spview3d
 *
 * The scene tab rail's tab shape: a folder tab lying on its side. Its base is
 * the window edge (left), its two ends slant in toward the viewport, and the
 * two corners on the viewport side are softly rounded.
 */

#include <algorithm>
#include <cmath>

#include "BLI_rect.hh"

#include "DNA_userdef_types.h"

#include "GPU_immediate.hh"
#include "GPU_state.hh"

#include "UI_interface_c.hh"

#include "view3d_scenes_drawer.hh"

namespace blender {

/** Points along each rounded corner, and how far along both sides it starts (UI units). */
constexpr int CORNER_POINTS = 7;
constexpr float CORNER = 5.0f;
constexpr int OUTLINE_POINTS = 2 + 2 * CORNER_POINTS;

void view3d_scenes_rail_draw_tab(const rctf &tab,
                                 const float slant,
                                 const float fill_edge[4],
                                 const float fill_view[4],
                                 const float border[4])
{
  const float cut = std::min(slant, 0.5f * BLI_rctf_size_y(&tab));
  const float width = BLI_rctf_size_x(&tab);
  const float slope = std::sqrt(width * width + cut * cut);
  const float corner = std::min(CORNER * UI_SCALE_FAC,
                                std::max(0.0f, 0.5f * BLI_rctf_size_y(&tab) - cut));
  /* One step of `corner` back along a slanted end. */
  const float back_x = corner * width / slope;
  const float back_y = corner * cut / slope;

  /* From the bottom of the base, round the viewport side, to its top. */
  float outline[OUTLINE_POINTS][2];
  outline[0][0] = outline[OUTLINE_POINTS - 1][0] = tab.xmin;
  outline[0][1] = tab.ymin;
  outline[OUTLINE_POINTS - 1][1] = tab.ymax;
  for (int i = 0; i < CORNER_POINTS; i++) {
    /* A curve from the slanted end to the upright side, pulled to the corner;
     * the top one is its mirror image. */
    const float t = float(i) / float(CORNER_POINTS - 1);
    const float x = tab.xmax - (1.0f - t) * (1.0f - t) * back_x;
    const float y = cut - (1.0f - t) * (1.0f - t) * back_y + t * t * corner;
    outline[1 + i][0] = outline[OUTLINE_POINTS - 2 - i][0] = x;
    outline[1 + i][1] = tab.ymin + y;
    outline[OUTLINE_POINTS - 2 - i][1] = tab.ymax - y;
  }

  /* Drawing text (the label of the tab before this one) turns blending off. */
  GPU_blend(GPU_BLEND_ALPHA);
  {
    GPUVertFormat *format = immVertexFormat();
    const uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
    const uint col = GPU_vertformat_attr_add(
        format, "color", gpu::VertAttrType::SFLOAT_32_32_32_32);
    immBindBuiltinProgram(GPU_SHADER_3D_SMOOTH_COLOR);
    immBegin(GPU_PRIM_TRI_FAN, OUTLINE_POINTS);
    for (const auto &point : outline) {
      const float along = (point[0] - tab.xmin) / width;
      float color[4];
      for (int k = 0; k < 4; k++) {
        color[k] = fill_edge[k] + (fill_view[k] - fill_edge[k]) * along;
      }
      immAttr4fv(col, color);
      immVertex2f(pos, point[0], point[1]);
    }
    immEnd();
    immUnbindProgram();
  }

  /* The smooth line also hides the fill's stepped slants. The base has none:
   * the tab grows out of the window edge. */
  float viewport[4];
  GPU_viewport_size_get_f(viewport);
  const uint pos = GPU_vertformat_attr_add(
      immVertexFormat(), "pos", gpu::VertAttrType::SFLOAT_32_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_POLYLINE_UNIFORM_COLOR);
  immUniform2fv("viewportSize", &viewport[2]);
  immUniform1f("lineWidth", 1.2f * UI_SCALE_FAC);
  immUniform1i("lineSmooth", 1);
  immUniformColor4fv(border);
  immBegin(GPU_PRIM_LINE_STRIP, OUTLINE_POINTS);
  for (const auto &point : outline) {
    immVertex3f(pos, point[0], point[1], 0.0f);
  }
  immEnd();
  immUnbindProgram();
}

}  // namespace blender
