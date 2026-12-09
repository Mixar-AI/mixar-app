/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup edinterface
 *
 * Mixar QA harness: JSON dump of the live widget tree. See the header for
 * intent. Rects are converted to WINDOW pixel coordinates (origin bottom-left)
 * so they can be fed straight into ``Window.event_simulate``.
 */

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "BLI_listbase.hh"
#include "BLI_rect.hh"
#include "BLI_string.hh"
#include "BLI_utildefines.hh"

#include "DNA_screen_types.h"
#include "DNA_windowmanager_types.h"
#include "ED_agent_bubble_motion.hh"

#include "BKE_screen.hh"

#include "RNA_access.hh"
#include "UI_mixar.hh"

#include "UI_interface_c.hh"

#include "WM_api.hh"
#include "WM_mixar.hh"
#include "WM_types.hh"

#include "interface_intern.hh"
#include "interface_mixar_multiline_qa.hh"
#include "interface_mixar_section.hh"
#include "interface_qa_inspect.hh"
#include "interface_qa_button_type.hh"

/* Mixar 5.2 port: namespace wrap. */
namespace blender {

struct MixarQAProviderEntry {
  int spacetype;
  MixarQATargetProvider fn;
};

/* Registration happens once per spacetype during startup; reads are
 * main-thread only, so no locking is needed. */
static std::vector<MixarQAProviderEntry> &qa_providers()
{
  static std::vector<MixarQAProviderEntry> providers;
  return providers;
}

void Mixar_qa_register_target_provider(int spacetype, MixarQATargetProvider fn)
{
  qa_providers().push_back({spacetype, fn});
}

namespace {

void json_escape_append(std::string &out, const char *str, const size_t len)
{
  for (size_t i = 0; i < len; i++) {
    const unsigned char c = (unsigned char)str[i];
    switch (c) {
      case '"':
        out += "\\\"";
        break;
      case '\\':
        out += "\\\\";
        break;
      case '\n':
        out += "\\n";
        break;
      case '\r':
        out += "\\r";
        break;
      case '\t':
        out += "\\t";
        break;
      default:
        if (c < 0x20) {
          char buf[8];
          SNPRINTF(buf, "\\u%04x", int(c));
          out += buf;
        }
        else {
          out += char(c);
        }
        break;
    }
  }
}

void json_str(std::string &out, const char *key, const std::string &value)
{
  out += '"';
  out += key;
  out += "\":\"";
  json_escape_append(out, value.data(), value.size());
  out += '"';
}

/* A widget scrolled out of its region still has valid geometry, but in window
 * space that rect lands outside the region — often on top of a different area
 * entirely. Clicking its centre would hit the wrong thing, so intersect with
 * the region and drop anything with nothing left visible. */
bool qa_clip_to_region(const ARegion *region, rcti *rect)
{
  rcti clipped;
  if (!BLI_rcti_isect(rect, &region->winrct, &clipped)) {
    return false;
  }
  if (BLI_rcti_size_x(&clipped) <= 0 || BLI_rcti_size_y(&clipped) <= 0) {
    return false;
  }
  *rect = clipped;
  return true;
}

void qa_emit_custom_targets(std::string &out,
                            bool &first_widget,
                            const wmWindow *win,
                            const ScrArea *area,
                            const ARegion *region)
{
  std::vector<MixarQATarget> targets;

  /* Sidebar category tabs (the vertical "Image Gen / Video Gen / ..." strip).
   * Since Blender 5.2 these are real ``ButtonType::Tab`` buttons in the
   * region's ``panel_category_tabs`` block (``panel_category_tabs_draw_all``),
   * each bound to ``Region.active_panel_category`` with ``hardmax`` set to the
   * category index — the same lookup upstream's own
   * ``panel_category_show_active_tab`` performs. The generic widget loop below
   * already lists them as plain Tab widgets, but their label is translated and
   * abbreviated in compact mode, so keep exporting the stable ``panel_tab``
   * surface keyed on the untranslated category idname. The Mixie sidebar never
   * builds that block: area.cc routes it to Mixar's own GPU strip, whose click
   * hit-rects are recorded at draw time — read those through
   * ``UI_mixar_panel_category_tab_rect_get``, never re-derive the layout. */
  if (region->runtime != nullptr &&
      !BLI_listbase_is_empty(&region->runtime->panels_category))
  {
    /* `lookup_default_as`, never `lookup_as`: the latter asserts the key exists
     * and dereferences a null slot in release builds, and the Mixie sidebar
     * draws its own category strip without ever creating this block. */
    const blender::ui::Block *tabs = region->runtime->block_name_map.lookup_default_as(
        "panel_category_tabs", nullptr);
    const char *active = blender::ui::panel_category_active_get(const_cast<ARegion *>(region),
                                                                false);
    int index = 0;
    for (const PanelCategoryDyn &pc : region->runtime->panels_category) {
      /* Region-relative pixels from either source. */
      rcti pix;
      bool found = false;
      if (tabs != nullptr) {
        for (const std::unique_ptr<blender::ui::Button> &but_ptr : tabs->buttons_ptrs) {
          const blender::ui::Button *but = but_ptr.get();
          if (but->type != blender::ui::ButtonType::Tab || int(but->hardmax) != index) {
            continue;
          }
          blender::ui::button_to_pixelrect(&pix, region, tabs, but);
          found = true;
          break;
        }
      }
      else {
        found = blender::ui::UI_mixar_panel_category_tab_rect_get(region, pc.idname, &pix);
      }
      if (found) {
        MixarQATarget t;
        t.surface = "panel_tab";
        t.text = pc.idname;
        t.sel = (active != nullptr && STREQ(active, pc.idname));
        t.rect_win.xmin = region->winrct.xmin + pix.xmin;
        t.rect_win.xmax = region->winrct.xmin + pix.xmax;
        t.rect_win.ymin = region->winrct.ymin + pix.ymin;
        t.rect_win.ymax = region->winrct.ymin + pix.ymax;
        targets.push_back(std::move(t));
      }
      index++;
    }
  }

  for (const MixarQAProviderEntry &entry : qa_providers()) {
    if (entry.spacetype == area->spacetype) {
      entry.fn(win, area, region, targets);
    }
  }
  for (const MixarQATarget &t : targets) {
    rcti rect = t.rect_win;
    if (!t.window_level && !qa_clip_to_region(region, &rect)) {
      continue;
    }
    if (!first_widget) {
      out += ',';
    }
    first_widget = false;
    out += "\n{";
    out += "\"w\":" + std::to_string(uintptr_t(win)) + ',';
    out += "\"a\":" + std::to_string(uintptr_t(area)) + ',';
    out += "\"at\":" + std::to_string(int(area->spacetype)) + ',';
    out += "\"r\":" + std::to_string(uintptr_t(region)) + ',';
    out += "\"rt\":" + std::to_string(int(region->regiontype)) + ',';
    out += "\"type\":\"Custom\",";
    json_str(out, "surface", t.surface);
    out += ',';
    json_str(out, "text", t.text);
    out += ',';
    if (!t.value.empty()) {
      json_str(out, "value", t.value);
      out += ',';
    }
    if (!t.detail.empty()) {
      json_str(out, "detail", t.detail);
      out += ',';
    }
    if (t.index >= 0) {
      out += "\"index\":" + std::to_string(t.index) + ',';
    }
    out += "\"rect\":[" + std::to_string(rect.xmin) + ',' + std::to_string(rect.ymin) +
           ',' + std::to_string(rect.xmax) + ',' + std::to_string(rect.ymax) + "],";
    out += std::string("\"enabled\":") + (t.enabled ? "true" : "false");
    if (t.sel) {
      out += ",\"sel\":true";
    }
    out += '}';
  }
}

void qa_dump_region(std::string &out,
                    bool &pending,
                    bool &first_widget,
                    const wmWindow *win,
                    const ScrArea *area, /* may be null for screen-level popups */
                    const ARegion *region,
                    const bool is_popup)
{
  if (region->flag & RGN_FLAG_HIDDEN) {
    return;
  }
  if (BLI_rcti_size_x(&region->winrct) <= 0 || BLI_rcti_size_y(&region->winrct) <= 0) {
    return;
  }
  /* Timers can inspect between an edit and the redraw which replaces buttons.
   * Their RNA targets may already be freed. Do not inspect a pending rebuild
   * (or a re-entrant draw), including custom providers and panel tab blocks. */
  if (region->runtime == nullptr ||
      (region->runtime->do_draw & (RGN_DRAW | RGN_DRAW_PARTIAL | RGN_DRAWING | RGN_REFRESH_UI)))
  {
    pending = true;
    return;
  }
  if (area != nullptr) {
    qa_emit_custom_targets(out, first_widget, win, area, region);
  }

  for (const blender::ui::Block &block : region->runtime->uiblocks) {
    /* NOTE: deliberately NOT filtered on `block.active`. That flag means
     * "rebuilt during the current free-inactive pass", not "on screen": every
     * region that is not mid-redraw carries live blocks with it clear, and
     * filtering on it dropped ~95% of the UI (measured: 11 widgets instead of
     * several hundred, the whole topbar and island missing). */
    /* block_region_set retains the replaced block until free-inactive runs.
     * The name map identifies the current block without relying on active. */
    if (region->runtime->block_name_map.lookup_default(block.name, nullptr) != &block) {
      continue;
    }
    for (const std::unique_ptr<blender::ui::Button> &but_ptr : block.buttons_ptrs) {
      const blender::ui::Button *but = but_ptr.get();
      if (but->flag & blender::ui::UI_HIDDEN) {
        continue;
      }
      if (ELEM(but->type, blender::ui::ButtonType::Sepr, blender::ui::ButtonType::SeprLine)) {
        continue;
      }

      rcti pix;
      blender::ui::button_to_pixelrect(&pix, region, &block, but);
      const rcti layout_pix = pix;
      if (!blender::ui::mixar_block_clip_pixelrect(region, &block, &pix)) {
        continue;
      }

      /* Region-space pixels -> window pixels (origin bottom-left), the same
       * space ``Window.event_simulate`` consumes. Clipped to the region so a
       * scrolled-away button never reports a rect over some other area. */
      rcti rect;
      rect.xmin = region->winrct.xmin + pix.xmin;
      rect.xmax = region->winrct.xmin + pix.xmax;
      rect.ymin = region->winrct.ymin + pix.ymin;
      rect.ymax = region->winrct.ymin + pix.ymax;
      if (!qa_clip_to_region(region, &rect)) {
        continue;
      }

      if (!first_widget) {
        out += ',';
      }
      first_widget = false;

      out += "\n{";
      out += "\"w\":" + std::to_string(uintptr_t(win)) + ',';
      out += "\"a\":" + std::to_string(uintptr_t(area)) + ',';
      out += "\"at\":" + std::to_string(area ? int(area->spacetype) : -1) + ',';
      out += "\"r\":" + std::to_string(uintptr_t(region)) + ',';
      out += "\"rt\":" + std::to_string(int(region->regiontype)) + ',';
      if (is_popup) {
        out += "\"popup\":true,";
      }
      if (block.panel != nullptr) {
        const Panel *panel = block.panel;
        const char *panel_id = (panel->type != nullptr) ? panel->type->idname :
                                                          panel->panelname;
        json_str(out, "panel", panel_id ? panel_id : "");
        out += ',';
      }
      if (!block.name.empty()) {
        json_str(out, "block", block.name);
        out += ',';
      }

      out += "\"type\":\"";
      out += mixar_qa::but_type_name(but->type);
      out += "\",";

      const std::string &text = but->drawstr.empty() ? but->str : but->drawstr;
      json_str(out, "mixar_component", blender::ui::mixar_component_name(but->mixar_style.component));
      out += ',';
      json_str(out, "mixar_theme", blender::ui::mixar_theme_name(but->mixar_style.theme));
      out += ',';
      json_str(out, "mixar_variant", blender::ui::mixar_variant_name(but->mixar_style.variant));
      out += ',';
      const auto motion = blender::ui::mixar_button_motion(*but);
      out += "\"mixar_motion\":{\"hover\":" + std::to_string(motion.hover) +
             ",\"press\":" + std::to_string(motion.press) +
             ",\"selected\":" + std::to_string(motion.selected) + "},";
      const bool secret = but->rnaprop && RNA_property_subtype(but->rnaprop) == PROP_PASSWORD;
      out += secret ? "\"secret\":true," : "";
      json_str(out, "text", secret ? std::string() : text);
      out += ',';
      /* The hint an empty field shows, as set by the code that built it. */
      if (but->placeholder != nullptr) {
        json_str(out, "placeholder", but->placeholder);
        out += ',';
      }
      if (secret) {
        json_str(out, "tip", "");
        out += ',';
      }
      else if (const char *owned_tip = blender::ui::mixar_button_tooltip_owned_text(*but)) {
        json_str(out, "tip", owned_tip);
        out += ',';
      }
      else if (!but->tip.is_empty()) {
        json_str(out, "tip", std::string(but->tip.data(), size_t(but->tip.size())));
        out += ',';
      }
      if (but->optype != nullptr) {
        json_str(out, "op", but->optype->idname);
        out += ',';
      }
      if (but->rnaprop != nullptr) {
        json_str(out, "prop", RNA_property_identifier(but->rnaprop));
        out += ',';
        const char *owner = nullptr;
        if (but->rnapoin.owner_id != nullptr) {
          owner = but->rnapoin.owner_id->name + 2;
        }
        else if (but->rnapoin.type != nullptr) {
          owner = RNA_struct_identifier(but->rnapoin.type);
        }
        if (owner != nullptr) {
          json_str(out, "prop_owner", owner);
          out += ',';
        }
      }

      out += "\"rect\":[" + std::to_string(rect.xmin) + ',' + std::to_string(rect.ymin) +
             ',' + std::to_string(rect.xmax) + ',' + std::to_string(rect.ymax) + "],";
      if (block.mixar_clip_rect) {
        out += "\"layout_rect\":[" + std::to_string(region->winrct.xmin + layout_pix.xmin) +
               ',' + std::to_string(region->winrct.ymin + layout_pix.ymin) +
               ',' + std::to_string(region->winrct.xmin + layout_pix.xmax) +
               ',' + std::to_string(region->winrct.ymin + layout_pix.ymax) + "],";
      }

      out += std::string("\"enabled\":") +
             (((but->flag & blender::ui::BUT_DISABLED) == 0) ? "true" : "false");
      if (but->flag & blender::ui::UI_SELECT) {
        out += ",\"sel\":true";
      }
      out += blender::ui::mixar_text_edit_qa_json(*but, *region);
      out += '}';
    }
  }
}

}  // namespace

std::string Mixar_ui_qa_inspect_json(const wmWindowManager *wm)
{
  std::string out;
  out.reserve(1 << 16);

  const auto motion_stats = blender::ui::mixar_motion_stats();
  const auto cat_stats = ED_agent_bubble_motion_stats();
  const auto chat_stats = ED_agent_chat_animation_stats();
  out += "{\"motion\":{\"pending_regions\":" + std::to_string(motion_stats.pending_regions) +
         ",\"ticks\":" + std::to_string(motion_stats.ticks) +
         ",\"redraws\":" + std::to_string(motion_stats.redraws) + "},\"mascot\":{\"ticks\":" +
         std::to_string(cat_stats.ticks) + ",\"redraws\":" + std::to_string(cat_stats.redraws) +
         ",\"fast_frames\":" + std::to_string(cat_stats.fast_frames) +
         ",\"quiet_frames\":" + std::to_string(cat_stats.quiet_frames) +
         ",\"scheduled\":" + (cat_stats.scheduled ? "true" : "false") +
         ",\"awaiting_draw\":" + (cat_stats.awaiting_draw ? "true" : "false") +
         ",\"next_frame_seconds\":" + std::to_string(cat_stats.next_frame_seconds) +
         "},\"chat_animation\":{\"ticks\":" + std::to_string(chat_stats.ticks) +
         ",\"scheduled\":" + (chat_stats.scheduled ? "true" : "false") + "},\n\"widgets\":[";

  /* Per window: `skipped` (wm_draw_update does not draw it: not on screen, so
   * no widgets and nothing to capture) and `pending` (one of its regions
   * awaits a redraw, so its export is incomplete). */
  std::string windows;
  bool first_widget = true;
  bool pending = false;
  for (const wmWindow &win_ref : wm->windows) {
    const wmWindow *win = &win_ref;
    const bScreen *screen = WM_window_get_active_screen(win);
    /* A skipped window never clears its redraw tags until shown again (the
     * island resting as a pill), so it must not hold the dump pending. */
    const bool skipped = screen == nullptr || Mixar_window_draw_skipped(win);
    bool win_pending = false;
    if (!skipped) {
      for (const ScrArea &area : screen->areabase) {
        for (const ARegion &region : area.regionbase) {
          qa_dump_region(out, win_pending, first_widget, win, &area, &region, false);
        }
      }
      /* Global areas: topbar / statusbar. */
      for (const ScrArea &area : win->global_areas.areabase) {
        for (const ARegion &region : area.regionbase) {
          qa_dump_region(out, win_pending, first_widget, win, &area, &region, false);
        }
      }
      /* Screen-level temporary regions: popups, menus, dropdowns, tooltips. */
      for (const ARegion &region : screen->regionbase) {
        qa_dump_region(out, win_pending, first_widget, win, nullptr, &region, true);
      }
    }
    pending |= win_pending;
    windows += std::string(windows.empty() ? "" : ",") + "{\"ptr\":" +
               std::to_string(uintptr_t(win)) + ",\"size\":[" + std::to_string(int(win->sizex)) +
               ',' + std::to_string(int(win->sizey)) + "],\"skipped\":" +
               (skipped ? "true" : "false") + ",\"pending\":" + (win_pending ? "true" : "false") +
               '}';
  }
  out += "\n],\"windows\":[" + windows + "],\"pending\":" + (pending ? "true" : "false") + '}';
  return out;
}

}  // namespace blender
