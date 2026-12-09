/* SPDX-FileCopyrightText: 2007 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * This file contains the splash screen logic (the `WM_OT_splash` operator).
 *
 * - Loads the splash image.
 * - Displaying version information.
 * - Lists New Files (application templates).
 * - Lists Recent files.
 * - Links to web sites.
 */

#include <algorithm>
#include <cstring>

#include "DNA_screen_types.h"
#include "DNA_userdef_types.h"
#include "DNA_windowmanager_types.h"

#include "BLI_listbase.hh"
#include "BLI_math_base_c.hh"
#include "BLI_path_utils.hh"
#include "BLI_utildefines.hh"

#include "BKE_blender_project.hh"
#include "BKE_blender_version.h"
#include "BKE_context.hh"
#include "BKE_preferences.h"

#include "BLT_translation.hh"

#include "IMB_imbuf_types.hh"

#include "ED_screen.hh"

#include "UI_interface.hh"
#include "UI_interface_icons.hh"
#include "UI_interface_layout.hh"
#include "UI_resources.hh"

#include "WM_api.hh"
#include "WM_mixar.hh"
#include "WM_types.hh"

#include "wm.hh"
#include "wm_splash_artwork.hh"

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Splash Screen
 * \{ */

/* The splash's floating-dock hold. Its buttons release it and so does the
 * pop-up's free callback; the owner key makes the second release a no-op
 * instead of undoing another dialog's hold (wm_mixar_modal_dialog.cc). */
static const char wm_mixar_splash_dock_owner = 0;

static void wm_mixar_floating_docks_suppress_for_modal(bContext *C)
{
  Mixar_floating_docks_hold(C, &wm_mixar_splash_dock_owner);
}

static void wm_mixar_floating_docks_restore_after_modal()
{
  Mixar_floating_docks_release(&wm_mixar_splash_dock_owner);
}

/* Mixar: number of splash popups currently alive. Incremented on invoke and
 * decremented by the popup's free callback, which runs on EVERY close path
 * (a button, click-outside, Escape, a file load removing the window's
 * handlers). Python reads it as `WindowManager.mixar_splash_open` so the
 * onboarding tour waits for a real dismissal: an idle splash stops
 * redrawing, so draw-staleness cannot tell "closed" from "still open". */
static int g_mixar_splash_open_count = 0;

bool Mixar_splash_is_open()
{
  return g_mixar_splash_open_count > 0;
}

static void wm_mixar_floating_docks_restore_after_modal_free(void * /*arg*/)
{
  if (g_mixar_splash_open_count > 0) {
    g_mixar_splash_open_count--;
  }
  wm_mixar_floating_docks_restore_after_modal();
}

static void wm_block_splash_close(bContext *C, ui::Block *block)
{
  wmWindow *win = CTX_wm_window(C);
  popup_block_close(C, win, block);
  wm_mixar_floating_docks_restore_after_modal();
}

static void wm_block_splash_add_label(ui::Block *block, const char *label, int x, int width, int y)
{
  if (!(label && label[0])) {
    return;
  }

  block_emboss_set(block, ui::EmbossType::None);

  ui::Button *but = uiDefBut(
      block, ui::ButtonType::Label, label, x, y, width, UI_UNIT_Y, nullptr, 0, 0, std::nullopt);
  button_drawflag_disable(but, ui::BUT_TEXT_LEFT);
  button_drawflag_enable(but, ui::BUT_TEXT_RIGHT);

  /* Regardless of theme, this text should always be bright white. */
  uchar color[4] = {255, 255, 255, 255};
  button_color_set(but, color);

  block_emboss_set(block, ui::EmbossType::Emboss);
}

/**
 * Close the splash when opening a file-selector.
 */
static void wm_block_splash_close_on_fileselect(bContext *C, void *arg1, void * /*arg2*/)
{
  wmWindow *win = CTX_wm_window(C);
  if (!win) {
    return;
  }

  /* Check for the event as this will run before the new window/area has been created. */
  bool has_fileselect = false;
  for (const wmEvent &event : win->runtime->event_queue) {
    if (event.type == EVT_FILESELECT) {
      has_fileselect = true;
      break;
    }
  }

  if (has_fileselect) {
    wm_block_splash_close(C, static_cast<ui::Block *>(arg1));
  }
}

#if defined(__APPLE__)
/* Check if Blender is running under Rosetta for the purpose of displaying a splash screen warning.
 * From Apple's WWDC 2020 Session - Explore the new system architecture of Apple Silicon Macs.
 * Time code: 14:31 - https://developer.apple.com/videos/play/wwdc2020/10686/ */

#  include <sys/sysctl.h>

static int is_using_macos_rosetta()
{
  int ret = 0;
  size_t size = sizeof(ret);

  if (sysctlbyname("sysctl.proc_translated", &ret, &size, nullptr, 0) != -1) {
    return ret;
  }
  /* If "sysctl.proc_translated" is not present then must be native. */
  if (errno == ENOENT) {
    return 0;
  }
  return -1;
}
#endif /* __APPLE__ */

/** Draw the artwork (`ibuf`, sized by #wm_block_splash_image; may be null) above the menu. */
static void wm_splash_draw_artwork(
    bContext *C, ui::Block *block, const uiStyle *style, int splash_width, ImBuf *ibuf)
{
  const int image_width = ibuf ? ibuf->x : splash_width;
  const int splash_height = ibuf ? ibuf->y : 0;
  const int image_x = (splash_width - image_width) / 2;
  /* This should never happen, if it does - don't crash. */
  if (ibuf) [[likely]] {
    ui::Button *but = uiDefButImage(
        block, ibuf, image_x, 0.5f * U.widget_unit, image_width, splash_height, nullptr);

    button_func_set(but, [block](bContext &C) { wm_block_splash_close(&C, block); });

    wm_block_splash_add_label(block,
                              BKE_blender_version_string(),
                              image_x,
                              image_width - 8.0 * UI_SCALE_FAC,
                              splash_height - 13.0 * UI_SCALE_FAC);
  }

  /* Banner image passed through the environment, to overlay on the splash and
   * indicate a custom Blender version. Transparency can be used. To replace the
   * full splash screen, see BLENDER_CUSTOM_SPLASH. */
  int banner_width = 0;
  int banner_height = 0;
  ImBuf *bannerbuf = wm_block_splash_banner_image(
      &banner_width, &banner_height, image_width, splash_height);
  if (bannerbuf) {
    ui::Button *banner_but = uiDefButImage(
        block, bannerbuf, image_x, 0.5f * U.widget_unit, banner_width, banner_height, nullptr);

    button_func_set(banner_but, [block](bContext &C) { wm_block_splash_close(&C, block); });
  }

  /* Floating project menu over the bottom right of the splash image, if a project is active or
   * there are recent projects. */
  const std::optional<std::string> project_name = BKE_blender_project_read_callback(
      CTX_data_main(C), [](const bke::BlenderProject *project) -> std::optional<std::string> {
        if (project == nullptr) {
          return std::nullopt;
        }
        return project->get_name();
      });
  if (project_name || !BKE_blender_project_recent_get().is_empty()) {
    const int project_margin = UI_UNIT_X / 2;
    const int project_width = UI_UNIT_X * 8;
    ui::Layout &project_layout = ui::block_layout(block,
                                                  ui::LayoutDirection::Vertical,
                                                  ui::LayoutType::Panel,
                                                  image_x + image_width - project_width - project_margin,
                                                  0.5f * U.widget_unit + project_margin +
                                                      UI_UNIT_Y,
                                                  project_width,
                                                  0,
                                                  0,
                                                  style);
    project_layout.menu("WM_MT_splash_project",
                        project_name ? StringRef(*project_name) : IFACE_("Project"),
                        ICON_PROJECT);
  }
}

/**
 * The narrowest the splash gets (in UI units) when a short window narrows it to fit the art:
 * the two-column mode picker and the lists stay legible down to this width.
 */
constexpr float SPLASH_MIN_WIDTH_UNITS = 30.0f;

static ui::Block *wm_block_splash_create(bContext *C, ARegion *region, void * /*arg*/)
{
  const uiStyle *style = ui::style_get_dpi();

  ui::Block *block = block_begin(C, region, "splash", ui::EmbossType::Emboss);

  /* Note on #BLOCK_NO_WIN_CLIP, the window size is not always synchronized
   * with the OS when the splash shows, window clipping in this case gives
   * ugly results and clipping the splash isn't useful anyway, just disable it #32938. */
  block_flag_enable(block, ui::BLOCK_LOOP | ui::BLOCK_KEEP_OPEN | ui::BLOCK_NO_WIN_CLIP);
  block_theme_style_set(block, ui::BLOCK_THEME_STYLE_POPUP);

  int splash_width = style->widget.points * 75 * UI_SCALE_FAC;
  CLAMP_MAX(splash_width, WM_window_native_pixel_x(CTX_wm_window(C)) * 0.7f);
  const int layout_margin_x = UI_SCALE_FAC * 26;
  ui::Layout &layout = ui::block_layout(block,
                                        ui::LayoutDirection::Vertical,
                                        ui::LayoutType::Panel,
                                        layout_margin_x,
                                        0,
                                        splash_width - (layout_margin_x * 2),
                                        UI_SCALE_FAC * 110,
                                        0,
                                        style);

  MenuType *mt;

  /* Draw setup screen if no preferences have been saved yet. */
  if (!bke::preferences::exists()) {
    mt = WM_menutype_find("WM_MT_splash_quick_setup", true);

    /* The #BLOCK_QUICK_SETUP flag prevents the button text from being left-aligned,
     * as it is for all menus due to the #BLOCK_LOOP flag, see in #ui_def_but. */
    block_flag_enable(block, ui::BLOCK_QUICK_SETUP);
  }
  else {
    mt = WM_menutype_find("WM_MT_splash", true);
  }

  block_func_set(block, wm_block_splash_close_on_fileselect, block, nullptr);

  if (mt) {
    ui::menutype_draw(C, mt, &layout);
  }

/* Displays a warning if blender is being emulated via Rosetta (macOS) or XTA (Windows) */
#if defined(__APPLE__) || defined(_M_X64)
#  if defined(__APPLE__)
  if (is_using_macos_rosetta() > 0)
#  elif defined(_M_X64)
  const char *proc_id = BLI_getenv("PROCESSOR_IDENTIFIER");
  if (proc_id && strncmp(proc_id, "ARM", 3) == 0)
#  endif
  {
    layout.separator(2.0f, ui::LayoutSeparatorType::Line);

    /* Mixar: plain warning row — no Blender-docs "Learn More" link. */
    ui::Layout &row = layout.row(true);
    row.label(RPT_("Intel binary detected. Expect reduced performance."), ICON_STATUS_WARNING_FILLED);

    layout.separator();
  }
#endif

  /* The menu starts at y=0 and grows down. Fit the art above its actual rows, leaving
   * room for the image offset and popup margins at both edges of the window. */
  const int menu_bottom = ui::block_layout_resolve(block).y;
  const int max_height = WM_window_native_pixel_y(CTX_wm_window(C)) + menu_bottom - 2 * UI_UNIT_Y;
  if (splash_width > 0 && max_height > 0) {
    /* Would be nice to support caching this, so it only has to be re-read (and likely resized)
     * on first draw or if the image changed. */
    const int min_width = std::min(splash_width, int(SPLASH_MIN_WIDTH_UNITS * UI_UNIT_X));
    ImBuf *ibuf = wm_block_splash_image(CTX_data_main(C), splash_width, min_width, max_height);
    if (ibuf && ibuf->x < splash_width) {
      /* The window is too short for the art at the full width. The whole splash narrows to
       * the art's width, menu rows included, so the art keeps spanning the splash instead of
       * floating in a wider popup. The menu's height does not depend on its width, so its
       * laid-out rows are scaled rather than drawn again. */
      const float menu_width = splash_width - 2 * layout_margin_x;
      const float factor = (ibuf->x - 2 * layout_margin_x) / menu_width;
      ui::block_mixar_scale_x(block, layout_margin_x, factor);
      splash_width = ibuf->x;
    }
    wm_splash_draw_artwork(C, block, style, splash_width, ibuf);
  }
  block_bounds_set_centered(block, 0);

  return block;
}

static wmOperatorStatus wm_splash_invoke(bContext *C,
                                         wmOperator * /*op*/,
                                         const wmEvent * /*event*/)
{
  wm_mixar_floating_docks_suppress_for_modal(C);
  g_mixar_splash_open_count++;
  ui::popup_block_invoke(
      C, wm_block_splash_create, nullptr, wm_mixar_floating_docks_restore_after_modal_free);

  return OPERATOR_FINISHED;
}

void WM_OT_splash(wmOperatorType *ot)
{
  ot->name = "Splash Screen";
  ot->idname = "WM_OT_splash";
  ot->description = "Open the splash screen with release info";

  ot->invoke = wm_splash_invoke;
  ot->poll = WM_operator_winactive;
}

/** \} */

}  // namespace blender
