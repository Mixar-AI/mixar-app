/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** Scrollable node-template strip: scroll state, paging, edge fades. */

#include "mixie_moodboard_template_strip.hh"
#include "mixie_moodboard_ops_common.hh"
#include "../interface/interface_intern.hh"

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <string>
#include <utility>
#include <vector>

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"
#include "BLI_rect.hh"
#include "BLI_string.hh"
#include "BLI_time.hh"

#include "BLT_translation.hh"

#include "BKE_context.hh"
#include "BKE_screen.hh"

#include "DNA_screen_types.h"
#include "DNA_space_types.h"
#include "DNA_windowmanager_types.h"

#include "ED_moodboard_drawer.hh"
#include "ED_screen.hh"

#include "GPU_immediate.hh"
#include "GPU_state.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"

#include "UI_mixar.hh"
#include "UI_mixar_theme.hh"

#include "WM_api.hh"
#include "WM_types.hh"
#include "wm_event_types.hh"

namespace blender::ed::mixie {

static constexpr char template_operator[] = "MIXIE_OT_moodboard_add_template";
static constexpr char strip_keymap[] = "Moodboard Template Strip";
/* Page scrolls ease out over this long; wheel and trackpad follow at once. */
static constexpr double page_seconds = 0.22;

struct StripState {
  float scroll = 0.0f;
  float scroll_max = 0.0f;
  /* Region pixels: the whole strip including arrows (x), the button row (y). */
  rcti strip = {};
  /* Button row left free by the arrows this frame. */
  rcti view = {};
  int arrow_w = 0;
  int gap = 0;
  int fade_w = 0;
  bool prev = false;
  bool next = false;
  /* Template button x-extents at scroll 0, left to right. */
  std::vector<std::pair<float, float>> edges;
  /* Bumped by every scroll so a running page animation yields to newer input. */
  int serial = 0;
};

/* Keyed by host region; runtime-only and tiny (one entry per canvas host).
 * std containers, not guarded allocation: this lives until process exit. */
static std::vector<std::pair<const ARegion *, StripState>> &strip_states()
{
  static std::vector<std::pair<const ARegion *, StripState>> states;
  return states;
}

static StripState *strip_state_find(const ARegion *region)
{
  for (auto &[key, state] : strip_states()) {
    if (key == region) {
      return &state;
    }
  }
  return nullptr;
}

static StripState &strip_state_ensure(const ARegion *region)
{
  if (StripState *state = strip_state_find(region)) {
    return *state;
  }
  strip_states().emplace_back(region, StripState{});
  return strip_states().back().second;
}

float moodboard_template_strip_scroll(const ARegion *region)
{
  const StripState *state = strip_state_find(region);
  return state ? state->scroll : 0.0f;
}

static void strip_view_update(StripState &state)
{
  state.prev = state.scroll > 0.5f;
  state.next = state.scroll < state.scroll_max - 0.5f;
  state.view = state.strip;
  if (state.prev) {
    state.view.xmin += state.arrow_w + state.gap;
  }
  if (state.next) {
    state.view.xmax -= state.arrow_w + state.gap;
  }
}

MoodboardTemplateStripArrows moodboard_template_strip_resolve(ARegion *region,
                                                              ui::Block *block,
                                                              const rcti &strip,
                                                              const rctf &bounds)
{
  StripState &state = strip_state_ensure(region);
  state.arrow_w = int(1.6f * UI_UNIT_X);
  state.gap = ui::style_get_dpi()->buttonspacex;
  state.fade_w = int(2.0f * UI_UNIT_X);
  state.strip = strip;

  float xmin = FLT_MAX, xmax = -FLT_MAX, ymin = FLT_MAX, ymax = -FLT_MAX;
  for (const ui::Button &button : block->buttons()) {
    if (button.optype && STREQ(button.optype->idname, template_operator)) {
      xmin = std::min(xmin, button.rect.xmin);
      xmax = std::max(xmax, button.rect.xmax);
      ymin = std::min(ymin, button.rect.ymin);
      ymax = std::max(ymax, button.rect.ymax);
    }
  }

  MoodboardTemplateStripArrows arrows;
  rctf clip = bounds;
  if (xmin > xmax) {
    state.scroll = state.scroll_max = 0.0f;
    state.edges.clear();
    state.prev = state.next = false;
    ui::mixar_block_clip_set(block, clip);
    return arrows;
  }

  /* The block was laid out at `strip.xmin - scroll`. */
  state.scroll_max = std::max(0.0f, xmax + state.scroll - float(strip.xmax));
  const float clamped = std::clamp(state.scroll, 0.0f, state.scroll_max);
  if (clamped != state.scroll) {
    ui::block_translate(block, state.scroll - clamped, 0.0f);
    xmin += state.scroll - clamped;
    xmax += state.scroll - clamped;
    state.scroll = clamped;
  }

  state.edges.clear();
  for (const ui::Button &button : block->buttons()) {
    if (button.optype && STREQ(button.optype->idname, template_operator)) {
      state.edges.emplace_back(button.rect.xmin + state.scroll, button.rect.xmax + state.scroll);
    }
  }
  std::sort(state.edges.begin(), state.edges.end());

  state.strip.ymin = int(std::floor(ymin));
  state.strip.ymax = int(std::ceil(ymax));
  strip_view_update(state);

  clip.xmin = std::max(clip.xmin, float(state.view.xmin));
  clip.xmax = std::min(clip.xmax, float(state.view.xmax));
  ui::mixar_block_clip_set(block, clip);

  arrows.prev = state.prev;
  arrows.next = state.next;
  arrows.prev_rect = {state.strip.xmin, state.strip.xmin + state.arrow_w, state.strip.ymin,
                      state.strip.ymax};
  arrows.next_rect = {state.strip.xmax - state.arrow_w, state.strip.xmax, state.strip.ymin,
                      state.strip.ymax};
  return arrows;
}

void moodboard_template_strip_draw_fades(const ARegion *region)
{
  const StripState *state = strip_state_find(region);
  if (!state || (!state->prev && !state->next)) {
    return;
  }
  float canvas[4];
  ui::mixar_moodboard_canvas_color(canvas);
  const float ymin = float(state->strip.ymin) - 1.0f;
  const float ymax = float(state->strip.ymax) + 1.0f;

  const GPUBlend previous_blend = GPU_blend_get();
  GPU_blend(GPU_BLEND_ALPHA);
  GPUVertFormat *format = immVertexFormat();
  const uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
  const uint col = GPU_vertformat_attr_add(
      format, "color", gpu::VertAttrType::SFLOAT_32_32_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_SMOOTH_COLOR);
  /* Opaque canvas at `solid_x`, clear at `clear_x`: the cut button dissolves
   * into the board instead of ending at a hard scissor line. */
  const auto fade = [&](const float solid_x, const float clear_x) {
    immBegin(GPU_PRIM_TRI_STRIP, 4);
    immAttr4f(col, canvas[0], canvas[1], canvas[2], 1.0f);
    immVertex2f(pos, solid_x, ymin);
    immAttr4f(col, canvas[0], canvas[1], canvas[2], 1.0f);
    immVertex2f(pos, solid_x, ymax);
    immAttr4f(col, canvas[0], canvas[1], canvas[2], 0.0f);
    immVertex2f(pos, clear_x, ymin);
    immAttr4f(col, canvas[0], canvas[1], canvas[2], 0.0f);
    immVertex2f(pos, clear_x, ymax);
    immEnd();
  };
  if (state->prev) {
    fade(float(state->view.xmin), float(state->view.xmin + state->fade_w));
  }
  if (state->next) {
    fade(float(state->view.xmax), float(state->view.xmax - state->fade_w));
  }
  immUnbindProgram();
  GPU_blend(previous_blend);
}

/* -------------------------------------------------------------------- */
/** \name Scrolling
 * \{ */

/** The scroll that brings the next cut-off button fully into view. */
static float strip_page_target(const StripState &state, const int direction)
{
  /* Assume both arrows: a page lands mid-strip, where both show. */
  const float left = float(state.strip.xmin + state.arrow_w + state.gap + state.fade_w);
  const float right = float(state.strip.xmax - state.arrow_w - state.gap - state.fade_w);
  const float page = std::max(right - left, float(state.arrow_w));
  float target = state.scroll + direction * page;
  if (direction > 0) {
    for (const auto &[a, b] : state.edges) {
      if (b - state.scroll > right + 1.0f) {
        if (a - left > state.scroll + 1.0f) {
          target = a - left;
        }
        break;
      }
    }
  }
  else {
    for (auto it = state.edges.rbegin(); it != state.edges.rend(); ++it) {
      if (it->first - state.scroll < left - 1.0f) {
        if (it->second - right < state.scroll - 1.0f) {
          target = it->second - right;
        }
        break;
      }
    }
  }
  return std::clamp(target, 0.0f, state.scroll_max);
}

static void strip_scroll_set(ARegion *region, StripState &state, const float scroll)
{
  state.scroll = std::clamp(scroll, 0.0f, state.scroll_max);
  strip_view_update(state);
  ED_region_tag_redraw(region);
}

struct StripScrollAnimation {
  wmTimer *timer = nullptr;
  float from = 0.0f;
  float to = 0.0f;
  double start = 0.0;
  int serial = 0;
};

static bool strip_scroll_poll(bContext *C)
{
  return moodboard_poll(C) && CTX_wm_region(C) != nullptr;
}

static wmOperatorStatus strip_scroll_exec(bContext *C, wmOperator *op)
{
  ARegion *region = CTX_wm_region(C);
  StripState *state = strip_state_find(region);
  if (!state || state->scroll_max <= 0.0f) {
    return OPERATOR_CANCELLED;
  }
  state->serial++;
  const int page = RNA_int_get(op->ptr, "page");
  const float target = page != 0 ? strip_page_target(*state, page) :
                                   state->scroll + RNA_int_get(op->ptr, "delta") * 2.5f *
                                                       UI_UNIT_X;
  strip_scroll_set(region, *state, target);
  return OPERATOR_FINISHED;
}

static void strip_scroll_end(bContext *C, wmOperator *op)
{
  StripScrollAnimation *animation = static_cast<StripScrollAnimation *>(op->customdata);
  if (animation) {
    WM_event_timer_remove(CTX_wm_manager(C), CTX_wm_window(C), animation->timer);
    MEM_delete(animation);
    op->customdata = nullptr;
  }
}

static bool strip_event_is_over(const ScrArea *area, const ARegion *region, const wmEvent *event);

static wmOperatorStatus strip_scroll_invoke(bContext *C, wmOperator *op, const wmEvent *event)
{
  ARegion *region = CTX_wm_region(C);
  StripState *state = strip_state_find(region);
  if (!state || state->scroll_max <= 0.0f) {
    /* Nothing overflows: the wheel belongs to the canvas behind. */
    return OPERATOR_PASS_THROUGH;
  }
  const int page = RNA_int_get(op->ptr, "page");
  if (page == 0) {
    if (!strip_event_is_over(CTX_wm_area(C), region, event)) {
      return OPERATOR_PASS_THROUGH;
    }
    state->serial++;
    float delta = RNA_int_get(op->ptr, "delta") * 2.5f * UI_UNIT_X;
    if (event->type == MOUSEPAN) {
      /* Pixel for pixel with the gesture, like a View2D pan: either axis
       * scrolls, whichever the fingers mostly moved along. */
      const int dx = event->prev_xy[0] - event->xy[0];
      const int dy = event->prev_xy[1] - event->xy[1];
      delta = float(std::abs(dx) >= std::abs(dy) ? dx : dy);
    }
    /* At an end the wheel is still the strip's: zooming the board from
     * over its toolbar would be a surprise. */
    strip_scroll_set(region, *state, state->scroll + delta);
    return OPERATOR_FINISHED;
  }

  StripScrollAnimation *animation = MEM_new<StripScrollAnimation>(__func__);
  animation->from = state->scroll;
  animation->to = strip_page_target(*state, page);
  animation->start = BLI_time_now_seconds();
  animation->serial = ++state->serial;
  animation->timer = WM_event_timer_add(CTX_wm_manager(C), CTX_wm_window(C), TIMER, 1.0 / 60.0);
  op->customdata = animation;
  WM_event_add_modal_handler(C, op);
  return OPERATOR_RUNNING_MODAL;
}

static wmOperatorStatus strip_scroll_modal(bContext *C, wmOperator *op, const wmEvent *event)
{
  StripScrollAnimation *animation = static_cast<StripScrollAnimation *>(op->customdata);
  if (event->type != TIMER || event->customdata != animation->timer) {
    return OPERATOR_PASS_THROUGH;
  }
  ARegion *region = CTX_wm_region(C);
  StripState *state = strip_state_find(region);
  if (!state || state->serial != animation->serial) {
    /* Newer wheel, trackpad or arrow input owns the strip now. */
    strip_scroll_end(C, op);
    return OPERATOR_FINISHED;
  }
  const float t = std::min(
      1.0f, float((BLI_time_now_seconds() - animation->start) / page_seconds));
  const float eased = 1.0f - (1.0f - t) * (1.0f - t) * (1.0f - t);
  strip_scroll_set(region, *state, animation->from + (animation->to - animation->from) * eased);
  if (t >= 1.0f) {
    strip_scroll_end(C, op);
    return OPERATOR_FINISHED;
  }
  return OPERATOR_RUNNING_MODAL;
}

static void strip_scroll_cancel(bContext *C, wmOperator *op)
{
  strip_scroll_end(C, op);
}

static std::string strip_scroll_get_description(bContext * /*C*/,
                                                wmOperatorType * /*ot*/,
                                                PointerRNA *ptr)
{
  const int page = RNA_int_get(ptr, "page");
  if (page > 0) {
    return TIP_("Show the next node templates");
  }
  if (page < 0) {
    return TIP_("Show the previous node templates");
  }
  return TIP_("Scroll the node templates");
}

void MIXIE_OT_moodboard_template_scroll(wmOperatorType *ot)
{
  ot->name = "Scroll Node Templates";
  ot->idname = "MIXIE_OT_moodboard_template_scroll";
  ot->description = "Scroll the node templates";
  ot->get_description = strip_scroll_get_description;
  ot->invoke = strip_scroll_invoke;
  ot->exec = strip_scroll_exec;
  ot->modal = strip_scroll_modal;
  ot->cancel = strip_scroll_cancel;
  ot->poll = strip_scroll_poll;
  ot->flag = OPTYPE_INTERNAL;
  /* SKIP_SAVE: an arrow's `page` must never be remembered and replayed onto
   * the next wheel notch, which would page (or, at an end, do nothing). */
  PropertyRNA *prop = RNA_def_int(ot->srna, "delta", 0, -100, 100, "Delta",
                                  "Wheel notches, positive scrolls toward the end", -10, 10);
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
  prop = RNA_def_int(ot->srna, "page", 0, -1, 1, "Page",
                     "Bring the next cut-off template into view: 1 forward, -1 back", -1, 1);
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Event routing
 * \{ */

/* Over the strip, and only while it overflows: everywhere else the wheel and
 * trackpad keep zooming and panning the board. */
static bool strip_event_is_over(const ScrArea *area, const ARegion *region, const wmEvent *event)
{
  if (!area || !region || !event) {
    return false;
  }
  if (area->spacetype == SPACE_VIEW3D) {
    if (view3d_moodboard_drawer_runtime_amount(region) < VIEW3D_MOODBOARD_DRAWER_CANVAS_MIN_AMOUNT)
    {
      return false;
    }
  }
  else if (area->spacetype != SPACE_MIXIE) {
    return false;
  }
  const StripState *state = strip_state_find(region);
  return state && state->scroll_max > 0.0f &&
         BLI_rcti_isect_pt(&state->strip,
                           event->xy[0] - region->winrct.xmin,
                           event->xy[1] - region->winrct.ymin);
}

void moodboard_template_strip_keymap(wmKeyConfig *keyconf)
{
  wmKeyMap *keymap = WM_keymap_ensure(keyconf, strip_keymap, SPACE_MIXIE, RGN_TYPE_WINDOW);
  if (!keymap->items.is_empty()) {
    return;
  }
  /* Mirrored in moodboard/ui/keymap.py: a keyconfig preset reload wipes
   * these C items, and the addon copy is what survives. */
  for (const auto &[type, delta] : {std::pair{WHEELDOWNMOUSE, 1}, std::pair{WHEELUPMOUSE, -1}}) {
    KeyMapItem_Params params{};
    params.type = type;
    params.value = KM_PRESS;
    wmKeyMapItem *kmi = WM_keymap_add_item(keymap, "MIXIE_OT_moodboard_template_scroll", &params);
    RNA_int_set(kmi->ptr, "delta", delta);
  }
  KeyMapItem_Params pan{};
  pan.type = MOUSEPAN;
  pan.value = KM_ANY;
  WM_keymap_add_item(keymap, "MIXIE_OT_moodboard_template_scroll", &pan);
}

void moodboard_template_strip_handlers_add(wmWindowManager *wm, ARegion *region)
{
  moodboard_template_strip_keymap(wm->runtime->defaultconf);
  wmKeyMap *keymap = WM_keymap_ensure(
      wm->runtime->defaultconf, strip_keymap, SPACE_MIXIE, RGN_TYPE_WINDOW);
  /* Ahead of View2D zoom/pan and of the UI handlers, which would leave a
   * wheel over a template button to the canvas. */
  WM_event_add_keymap_handler_priority(&region->runtime->handlers, keymap, 0);
}

/** \} */

}  // namespace blender::ed::mixie
