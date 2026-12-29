/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spview3d
 *
 * Scene tab rail painting: a narrow, transparent strip floating over the left
 * edge of the main 3D View with one vertical tab per scene, then a green "+"
 * tab. Each is a folder tab on its side (`view3d_scenes_rail_shape.cc`): its
 * base on the window edge, slanted ends, label rotated. The active
 * scene's tab is the N-panel's header grey, the others its body grey, faded;
 * each carries an x (delete) at its top when there is more than one scene.
 *
 * The tab list is the Python mirror `wm.mixar_scene_tabs`; hit rects live in
 * the region runtime, in window pixels, laid out by this draw pass only.
 * Input: `view3d_scenes_rail_input.cc`.
 */

#include <algorithm>
#include <cmath>
#include <cstring>
#include <string>
#include <vector>

#include "MEM_guardedalloc.h"

#include "BLF_api.hh"

#include "BLI_math_base_c.hh"
#include "BLI_rect.hh"

#include "BKE_context.hh"
#include "BKE_screen.hh"

#include "BLT_translation.hh"

#include "DNA_screen_types.h"
#include "DNA_userdef_types.h"

#include "ED_screen.hh"
#include "ED_space_api.hh"

#include "GPU_framebuffer.hh"
#include "GPU_immediate.hh"
#include "GPU_state.hh"

#include "UI_interface.hh"
#include "UI_interface_c.hh"
#include "UI_interface_layout.hh"
#include "UI_mixar_theme.hh"
#include "UI_mixar.hh"
#include "UI_mixar_tokens.hh"
#include "UI_resources.hh"

#include "RNA_access.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "view3d_scenes_drawer.hh"

namespace blender {

namespace {

/* Unscaled UI units. The tab is the Moodboard grip's width. */
constexpr float TAB_W = VIEW3D_SCENES_RAIL_TAB_W;
constexpr float TOP_PAD = 4.0f;
constexpr float GAP = 2.0f;
/* How far a tab's ends slant in from its base to its viewport side. */
constexpr float SLANT = 8.0f;
constexpr float PLUS_H = 30.0f;
constexpr float TAB_MIN_H = 48.0f;
constexpr float TAB_MAX_H = 150.0f;
constexpr float LABEL_PAD = 9.0f;
constexpr float FONT = 12.0f;
/* The delete x sits at the top of a tab, above its label and below the slant. */
constexpr float CLOSE_H = 20.0f;
constexpr float CLOSE_DROP = 2.0f;
constexpr float CLOSE_ARM = 3.2f;

/* The N-panel's greys: the active tab is its panel-header grey (#303330),
 * the others its body / unselected-tab grey (#262626), faded. */
constexpr float ACTIVE_FILL[4] = {48.0f / 255.0f, 51.0f / 255.0f, 48.0f / 255.0f, 1.0f};
constexpr float IDLE_FILL[4] = {38.0f / 255.0f, 38.0f / 255.0f, 38.0f / 255.0f, 0.7f};
constexpr float IDLE_HOVER_FILL[4] = {38.0f / 255.0f, 38.0f / 255.0f, 38.0f / 255.0f, 0.95f};

float label_width(const int font, const std::string &text)
{
  return BLF_width(font, text.c_str(), text.size());
}

/** `text` cut with an ellipsis to fit `max_w` pixels. */
std::string elide(const int font, const std::string &text, const float max_w)
{
  if (label_width(font, text) <= max_w) {
    return text;
  }
  std::string cut = text;
  while (!cut.empty()) {
    cut.pop_back();
    /* Never leave half a UTF-8 sequence before the ellipsis. */
    while (!cut.empty() && (static_cast<unsigned char>(cut.back()) & 0xC0) == 0x80) {
      cut.pop_back();
    }
    if (!cut.empty() && (static_cast<unsigned char>(cut.back()) & 0xC0) == 0xC0) {
      cut.pop_back();
    }
    const std::string probe = cut + "\xE2\x80\xA6";
    if (label_width(font, probe) <= max_w) {
      return probe;
    }
  }
  return "";
}

void draw_vertical_label(const int font, const std::string &text, const rctf &tab,
                         const float color[4])
{
  const float text_w = label_width(font, text);
  const float text_h = BLF_height_max(font);
  BLF_color4fv(font, color);
  BLF_enable(font, BLF_ROTATION);
  BLF_rotation(font, float(M_PI_2));
  BLF_position(font,
               BLI_rctf_cent_x(&tab) + text_h * 0.32f,
               BLI_rctf_cent_y(&tab) - text_w * 0.5f,
               0.0f);
  BLF_draw(font, text.c_str(), text.size());
  BLF_rotation(font, 0.0f);
  BLF_disable(font, BLF_ROTATION);
}

void draw_plus(const rctf &tab, const float scale, const float color[4])
{
  const float cx = BLI_rctf_cent_x(&tab);
  const float cy = BLI_rctf_cent_y(&tab);
  const float arm = 5.0f * scale;
  const float half = 0.9f * scale;
  GPUVertFormat *format = immVertexFormat();
  const uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
  immUniformColor4fv(color);
  immRectf(pos, cx - arm, cy - half, cx + arm, cy + half);
  immRectf(pos, cx - half, cy - arm, cx + half, cy + arm);
  immUnbindProgram();
}

/** The x: two thin bars crossing at the box centre. */
void draw_cross(const rctf &box, const float scale, const float color[4])
{
  const float cx = BLI_rctf_cent_x(&box);
  const float cy = BLI_rctf_cent_y(&box);
  const float arm = CLOSE_ARM * scale;
  const float half = 0.75f * scale;
  GPUVertFormat *format = immVertexFormat();
  const uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
  immUniformColor4fv(color);
  immBegin(GPU_PRIM_TRIS, 12);
  for (const float sign : {1.0f, -1.0f}) {
    /* Bar from (-arm, -sign*arm) to (arm, sign*arm), `half` thick. */
    const float dx = arm, dy = sign * arm;
    const float len = std::sqrt(dx * dx + dy * dy);
    const float nx = -dy / len * half, ny = dx / len * half;
    const float ax = cx - dx, ay = cy - dy, bx = cx + dx, by = cy + dy;
    immVertex2f(pos, ax + nx, ay + ny);
    immVertex2f(pos, bx + nx, by + ny);
    immVertex2f(pos, bx - nx, by - ny);
    immVertex2f(pos, ax + nx, ay + ny);
    immVertex2f(pos, bx - nx, by - ny);
    immVertex2f(pos, ax - nx, ay - ny);
  }
  immEnd();
  immUnbindProgram();
}

rcti to_window(const rctf &local, const ARegion *region)
{
  rcti out;
  BLI_rcti_rctf_copy_round(&out, &local);
  BLI_rcti_translate(&out, region->winrct.xmin, region->winrct.ymin);
  return out;
}

/**
 * The tools (Zen's Move/Rotate/Scale pill, Engine's toolbar) stay at the
 * viewport's edge until the rail's tabs reach their rows; then the area
 * layout places them right of the rail (`area.cc`). Decided here, where the
 * rail's extent is known, and handed to the layout as a size update, never
 * laid out from the draw itself.
 */
void rail_tools_push_update(const bContext *C,
                            const ARegion *region,
                            ScenesDrawerRuntime *runtime,
                            const int rail_bottom_win,
                            const int rail_top_win)
{
  ScrArea *area = CTX_wm_area(C);
  ARegion *tools = area ? BKE_area_find_region_type(area, RGN_TYPE_TOOLS) : nullptr;
  bool push = false;
  rcti bounds;
  const bool tools_shown = tools != nullptr && tools->overlap && tools->runtime->visible &&
                           !(tools->flag & (RGN_FLAG_HIDDEN | RGN_FLAG_TOO_SMALL));
  if (tools_shown && ui::mixar_region_buttons_bounds(tools, &bounds)) {
    /* A couple of pixels of air: they move only once the tabs reach them. */
    const int margin = int(2.0f * UI_SCALE_FAC);
    push = bounds.ymax + margin >= rail_bottom_win && bounds.ymin <= rail_top_win;
    runtime->rail_push_retries = 3;
  }
  else if (tools_shown) {
    /* The rail draws before the tools, so on a screen's first draw (a
     * workspace switch) they have no buttons yet. Keep the last answer and
     * look again next frame, a bounded number of times; without this the
     * tools stayed over the rail until something else redrew it (a resize). */
    if (runtime->rail_push_retries > 0) {
      runtime->rail_push_retries--;
      WM_main_add_notifier(NC_SPACE | ND_SPACE_SCENES_DRAWER, nullptr);
    }
    return;
  }
  (void)region;
  if (push != runtime->rail_push_tools) {
    runtime->rail_push_tools = push;
    runtime->rail_layout_pending = true;
    WM_main_add_notifier(NC_SPACE | ND_SPACE_SCENES_DRAWER, nullptr);
  }
}

void with_alpha(const float src[4], const float alpha, float r_out[4])
{
  r_out[0] = src[0];
  r_out[1] = src[1];
  r_out[2] = src[2];
  r_out[3] = src[3] * alpha;
}

void read_string(PointerRNA *ptr, const char *name, std::string &out)
{
  out.clear();
  PropertyRNA *prop = RNA_struct_find_property(ptr, name);
  if (prop == nullptr) {
    return;
  }
  char fixed[256];
  char *buf = RNA_property_string_get_alloc(ptr, prop, fixed, sizeof(fixed), nullptr);
  out.assign(buf ? buf : "");
  if (buf != fixed && buf != nullptr) {
    MEM_delete_void(static_cast<void *>(buf));
  }
}

}  // namespace

void view3d_scenes_rail_sync_cards(const bContext *C, ScenesDrawerRuntime *runtime)
{
  runtime->cards.clear();
  wmWindowManager *wm = CTX_wm_manager(C);
  if (wm == nullptr) {
    return;
  }
  PointerRNA wm_ptr = RNA_id_pointer_create(&wm->id);
  PropertyRNA *tabs = RNA_struct_find_property(&wm_ptr, "mixar_scene_tabs");
  if (tabs == nullptr) {
    return;
  }
  auto read_int = [](PointerRNA *ptr, const char *name) {
    PropertyRNA *prop = RNA_struct_find_property(ptr, name);
    return prop ? RNA_property_int_get(ptr, prop) : 0;
  };
  auto read_bool = [](PointerRNA *ptr, const char *name) {
    PropertyRNA *prop = RNA_struct_find_property(ptr, name);
    return prop ? RNA_property_boolean_get(ptr, prop) : false;
  };
  CollectionPropertyIterator iter;
  RNA_property_collection_begin(&wm_ptr, tabs, &iter);
  while (iter.valid) {
    PointerRNA tab_ptr = iter.ptr;
    ScenesDrawerCard card;
    read_string(&tab_ptr, "scene_uid", card.scene_uid);
    read_string(&tab_ptr, "scene_name", card.scene_name);
    read_string(&tab_ptr, "session_id", card.session_id);
    PropertyRNA *status_prop = RNA_struct_find_property(&tab_ptr, "status");
    const int status = status_prop ? RNA_property_enum_get(&tab_ptr, status_prop) : 0;
    card.status = (status >= 0 && status <= 3) ? ScenesDrawerTabStatus(status) :
                                                 ScenesDrawerTabStatus::Idle;
    card.workers_done = read_int(&tab_ptr, "workers_done");
    card.workers_total = read_int(&tab_ptr, "workers_total");
    card.is_active = read_bool(&tab_ptr, "is_active");
    card.attention = read_bool(&tab_ptr, "attention");
    runtime->cards.push_back(std::move(card));
    RNA_property_collection_next(&iter);
  }
  RNA_property_collection_end(&iter);
}

void view3d_scenes_drawer_region_draw(const bContext *C, ARegion *region)
{
  ScenesDrawerRuntime *runtime = static_cast<ScenesDrawerRuntime *>(region->regiondata);
  if (runtime == nullptr || !view3d_scenes_drawer_area_hosts(CTX_wm_area(C))) {
    return;
  }
  ED_region_pixelspace(region);
  GPU_blend(GPU_BLEND_ALPHA);
  view3d_scenes_rail_sync_cards(C, runtime);
  runtime->rail_rects.assign(runtime->cards.size(), rcti{});
  runtime->rail_close_rects.assign(runtime->cards.size(), rcti{});
  runtime->rail_new_rect = {};
  /* The last scene cannot be deleted from its tab, as in the panel. */
  const bool closable = runtime->cards.size() > 1;

  /* The rail floats over the viewport (an overlap region, see `area.cc`):
   * everything but the tabs is transparent, like the Moodboard tab's gutter
   * on the other side. */
  GPU_clear_color(0.0f, 0.0f, 0.0f, 0.0f);

  const float scale = UI_SCALE_FAC;
  const float slant = SLANT * scale;
  const float close_h = closable ? CLOSE_H * scale : 0.0f;
  const float top = float(region->winy) - TOP_PAD * scale;
  const float bottom = TOP_PAD * scale;
  const int font = BLF_default();
  BLF_size(font, FONT * scale);
  const ui::mixar_tokens::Palette &zen = ui::mixar_tokens::mixar_zen();
  const float max_label = TAB_MAX_H * scale - 2.0f * LABEL_PAD * scale;

  /* Heights first: each tab hugs its label within the min/max. */
  std::vector<float> heights(runtime->cards.size());
  float content_h = 0.0f;
  for (size_t i = 0; i < runtime->cards.size(); i++) {
    const float want = label_width(font, runtime->cards[i].scene_name) + 2.0f * LABEL_PAD * scale;
    heights[i] = std::clamp(want, TAB_MIN_H * scale, TAB_MAX_H * scale) + close_h;
    content_h += heights[i] + (i > 0 ? GAP * scale : 0.0f);
  }

  /* "+" follows the last tab. When the tabs do not fit, it is pinned to the
   * bottom and the tabs scroll above it. */
  const float plus_block = (PLUS_H + GAP) * scale;
  const bool overflow = content_h + plus_block > top - bottom;
  const float list_top = top;
  const float list_bottom = overflow ? bottom + plus_block : bottom;
  const float list_h = std::max(0.0f, list_top - list_bottom);
  runtime->rail_scroll_max = std::max(0.0f, content_h - list_h);
  /* When the shown scene changes (a switch, "+", a delete, an agent), bring
   * its tab into view once; the user's own scrolling is left alone after. */
  float offset = 0.0f;
  for (size_t i = 0; i < runtime->cards.size(); i++) {
    const ScenesDrawerCard &card = runtime->cards[i];
    if (card.is_active) {
      if (card.scene_uid != runtime->rail_revealed_uid) {
        runtime->rail_revealed_uid = card.scene_uid;
        const float tab_top = offset;
        const float tab_bottom = tab_top + heights[i];
        if (tab_top < runtime->rail_scroll) {
          runtime->rail_scroll = tab_top;
        }
        else if (tab_bottom > runtime->rail_scroll + list_h) {
          runtime->rail_scroll = tab_bottom - list_h;
        }
      }
      break;
    }
    offset += heights[i] + GAP * scale;
  }
  runtime->rail_scroll = std::clamp(runtime->rail_scroll, 0.0f, runtime->rail_scroll_max);

  const float plus_top = overflow ? bottom + PLUS_H * scale :
                                    list_top - content_h - (content_h > 0.0f ? GAP * scale : 0.0f);
  rctf plus = {0.0f, TAB_W * scale, plus_top - PLUS_H * scale, plus_top};
  {
    MIXAR_THEME_LOAD(green, Selected);
    MIXAR_THEME_LOAD(dark, ViewportFill);
    float fill_a[4], fill_b[4];
    std::copy(green, green + 4, fill_a);
    std::copy(dark, dark + 4, fill_b);
    if (runtime->rail_hover == VIEW3D_SCENES_RAIL_HIT_NEW) {
      for (int k = 0; k < 3; k++) {
        fill_a[k] = std::min(1.0f, fill_a[k] * 1.25f);
      }
    }
    /* The Moodboard tab's colours: dark at the window edge, green toward the
     * viewport. */
    view3d_scenes_rail_draw_tab(plus, slant, fill_b, fill_a, zen.border);
    draw_plus(plus, scale, zen.strong);
    runtime->rail_new_rect = to_window(plus, region);
  }

  int scissor_prev[4];
  GPU_scissor_get(scissor_prev);
  GPU_scissor(region->winrct.xmin,
              region->winrct.ymin + int(list_bottom),
              region->winx,
              std::max(0, int(list_h)));

  float y = list_top + runtime->rail_scroll;
  for (size_t i = 0; i < runtime->cards.size(); i++) {
    const ScenesDrawerCard &card = runtime->cards[i];
    rctf tab = {0.0f, TAB_W * scale, y - heights[i], y};
    y = tab.ymin - GAP * scale;
    if (tab.ymin > list_top || tab.ymax < list_bottom) {
      continue;
    }
    const bool hot = runtime->rail_hover == int(i);
    const float *fill = card.is_active ? ACTIVE_FILL : (hot ? IDLE_HOVER_FILL : IDLE_FILL);
    view3d_scenes_rail_draw_tab(tab, slant, fill, fill, zen.border);

    float text[4];
    if (card.is_active) {
      std::copy(zen.strong, zen.strong + 4, text);
    }
    else {
      with_alpha(zen.text, hot ? 0.85f : 0.55f, text);
    }
    rctf label = tab;
    label.ymax -= close_h;
    draw_vertical_label(font, elide(font, card.scene_name, max_label), label, text);

    if (closable) {
      rctf close = {tab.xmin, tab.xmax, tab.ymax - close_h, tab.ymax};
      const bool close_hot = hot && runtime->rail_hover_close;
      float glyph[4];
      with_alpha(close_hot ? zen.danger : zen.text, close_hot ? 1.0f : 0.6f, glyph);
      rctf cross = close;
      BLI_rctf_translate(&cross, 0.0f, -CLOSE_DROP * scale);
      draw_cross(cross, scale, glyph);
      if (close.ymax <= list_top && close.ymin >= list_bottom) {
        runtime->rail_close_rects[i] = to_window(close, region);
      }
    }

    if (card.attention || card.status == ScenesDrawerTabStatus::Working) {
      /* A tab that needs the user (or is working) keeps a small dot at its
       * foot, where the label does not reach. */
      const float r = 2.6f * scale;
      const float cx = BLI_rctf_cent_x(&tab);
      const float cy = tab.ymin + 7.0f * scale;
      rctf dot = {cx - r, cx + r, cy - r, cy + r};
      ui::draw_roundbox_corner_set(ui::CNR_ALL);
      ui::draw_roundbox_4fv(&dot, true, r, card.attention ? zen.focus : zen.warning);
    }

    rctf hit = tab;
    hit.ymax = std::min(hit.ymax, list_top);
    hit.ymin = std::max(hit.ymin, list_bottom);
    runtime->rail_rects[i] = to_window(hit, region);
  }
  GPU_scissor(scissor_prev[0], scissor_prev[1], scissor_prev[2], scissor_prev[3]);

  rail_tools_push_update(C, region, runtime, region->winrct.ymin + int(plus.ymin),
                         region->winrct.ymin + int(top));
  GPU_blend(GPU_BLEND_NONE);
  /* Python POST_PIXEL handlers on the region type (the onboarding tour rings
   * "+" from one). */
  ED_region_draw_cb_draw(C, region, REGION_DRAW_POST_PIXEL);
}

}  // namespace blender
