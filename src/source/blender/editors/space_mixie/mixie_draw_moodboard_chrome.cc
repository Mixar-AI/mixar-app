/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** Shared, screen-space canvas chrome. Hosts only own placement and clipping. */

#include "mixie_moodboard_chrome.hh"
#include "mixie_moodboard_first_use.hh"
#include "mixie_moodboard_node_layout.hh"
#include "mixie_moodboard_template_drag.hh"
#include "mixie_moodboard_template_strip.hh"

#include <algorithm>
#include <cmath>

#include "BKE_screen.hh"
#include "BLF_api.hh"
#include "BLT_translation.hh"
#include "ED_screen.hh"
#include "UI_interface_layout.hh"
#include "UI_mixar.hh"
#include "UI_mixar_tokens.hh"
#include "WM_api.hh"

namespace blender::ed::mixie {

static rctf chrome_clip_bounds(const bContext *C)
{
  rctf clip;
  const rcti host = moodboard_canvas_host_rect(C);
  BLI_rctf_rcti_copy(&clip, &host);
  const rcti controls = moodboard_canvas_controls_rect(C);
  clip.xmin = std::max(clip.xmin, float(controls.xmin));
  return clip;
}

/** Lay a panel out at (x, y) and resolve it, leaving it open for the caller. */
static ui::Block *panel_block_begin(const bContext *C,
                                    ARegion *region,
                                    const char *panel_id,
                                    const int x,
                                    const int y,
                                    const int width,
                                    const int budget)
{
  PanelType *pt = WM_paneltype_find(panel_id, false);
  if (!pt || width <= 0 || (pt->poll && !pt->poll(C, pt))) {
    return nullptr;
  }
  ui::Block *block = ui::block_begin(C, region, panel_id, ui::EmbossType::Emboss);
  /* These blocks are painted last. Their actual bounds, including disabled
   * buttons, must also win over node controls in native hit testing. */
  ui::block_flag_enable(block, ui::BLOCK_CLIP_EVENTS);
  ui::mixar_block_clip_set(block, chrome_clip_bounds(C));
  ui::Layout &layout = ui::block_layout(block,
                                        ui::LayoutDirection::Vertical,
                                        ui::LayoutType::Panel,
                                        x, y, width, 0, 0, ui::style_get_dpi());
  /* UILayout.width is not an RNA property. Pass the resolved host budget
   * explicitly; region.width includes the rail and, in the editor, sidebars. */
  layout.context_int_set("moodboard_chrome_width", budget);
  layout.context_int_set("moodboard_chrome_font", BLF_default());
  layout.context_int_set("moodboard_chrome_gap", ui::style_get_dpi()->buttonspacex);
  layout.context_int_set("moodboard_chrome_widget_unit", UI_UNIT_X);
  ui::UI_paneltype_draw(const_cast<bContext *>(C), pt, &layout);
  moodboard_template_drag_buttons(C, block);
  ui::block_layout_resolve(block);
  return block;
}

static void panel_block_finish(const bContext *C, ui::Block *block)
{
  ui::block_bounds_set_normal(block, 0);
  ui::block_end(C, block);
  ui::block_draw(C, block);
}

static void draw_panel(const bContext *C,
                       ARegion *region,
                       const char *panel_id,
                       const int x,
                       const int y,
                       const int width)
{
  if (ui::Block *block = panel_block_begin(C, region, panel_id, x, y, width, width)) {
    panel_block_finish(C, block);
  }
}

/** One square button, laid out from the strip's own top so the rows align. */
static void draw_arrow(
    const bContext *C, ARegion *region, const char *panel_id, const rcti &rect, const int y)
{
  draw_panel(C, region, panel_id, rect.xmin, y, BLI_rcti_size_x(&rect));
}

void mixie_moodboard_chrome_draw(const bContext *C, ARegion *region)
{
  const rcti host = moodboard_canvas_host_rect(C);
  const auto metrics = moodboard_chrome_metrics(UI_SCALE_FAC);
  const int x = host.xmin + int(metrics.padding);
  const int y = host.ymax - int(metrics.padding);
  /* Only the add-tools rail sits lower; the template strip keeps the top edge. */
  const int rail_y = y - int(moodboard_chrome_rail_drop(UI_SCALE_FAC));
  const int rail = int(metrics.control_height);
  const int templates_x = x + rail + int(metrics.gap);
  const int available = host.xmax - int(metrics.padding) - templates_x;

  ED_region_pixelspace(region);
  draw_panel(C, region, "MIXIE_PT_canvas_tools", x, rail_y, rail);
  /* One scrollable strip holds every template; nothing hides behind a menu.
   * Its layout width is unbounded so fixed-width buttons never squeeze, and
   * the block is clipped to the strip, minus whichever arrows show. */
  if (available > 0) {
    const float scroll = moodboard_template_strip_scroll(region);
    const int layout_x = templates_x - int(std::lround(scroll));
    if (ui::Block *block = panel_block_begin(
            C, region, "MIXIE_PT_canvas_templates", layout_x, y, 1 << 15, available))
    {
      const rcti strip = {templates_x, templates_x + available, host.ymin, y};
      const MoodboardTemplateStripArrows arrows = moodboard_template_strip_resolve(
          region, block, strip, chrome_clip_bounds(C));
      panel_block_finish(C, block);
      moodboard_template_strip_draw_fades(region);
      if (arrows.prev) {
        draw_arrow(C, region, "MIXIE_PT_canvas_template_prev", arrows.prev_rect, y);
      }
      if (arrows.next) {
        draw_arrow(C, region, "MIXIE_PT_canvas_template_next", arrows.next_rect, y);
      }
    }
  }
  /* Resolve the real shortcut geometry before drawing its first-use cue. */
  moodboard_first_use_draw(C, region);
}

}  // namespace blender::ed::mixie
