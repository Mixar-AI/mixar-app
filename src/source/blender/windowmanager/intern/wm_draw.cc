/* SPDX-FileCopyrightText: 2007 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Handle OpenGL buffers for windowing, also paint cursor.
 */

#include <cstdlib>
#include <cstring>

#include "DNA_camera_types.h"
#include "DNA_color_types.h"
#include "DNA_listBase.h"
#include "DNA_object_types.h"
#include "DNA_screen_types.h"
#include "DNA_space_types.h"
#include "DNA_userdef_types.h"
#include "DNA_view3d_types.h"
#include "DNA_windowmanager_types.h"

#include "MEM_guardedalloc.h"

#include "BLI_function_ref.hh"
#include "BLI_listbase.hh"
#include "BLI_math_matrix_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_rect.hh"
#include "BLI_utildefines.hh"
#include "BLI_set.hh"

#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_image.hh"
#include "BKE_layer.hh"
#include "BKE_main.hh"
#include "BKE_scene.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"
#include "BKE_screen.hh"

#include "RNA_enum_types.hh"
#include "RNA_access.hh"

#include "GHOST_IContext.hh"
#include "GHOST_ISystem.hh"
#include "GHOST_IWindow.hh"
#include "GHOST_Rect.hh"
#include "GHOST_Types.hh"

#include "ED_node.hh"
#include "ED_screen.hh"
#include "ED_space_api.hh"
#include "ED_scenes_drawer.hh"
#include "ED_view3d.hh"

#include "GPU_batch_presets.hh"
#include "GPU_capabilities.hh"
#include "GPU_context.hh"
#ifdef WITH_OPENGL_BACKEND
#  include "DRW_mixar_gl_orphans.hh"
#  include "GPU_mixar_gl_orphans.hh"
#endif
#include "GPU_debug.hh"
#include "GPU_framebuffer.hh"
#include "GPU_immediate.hh"
#include "GPU_matrix.hh"
#include "GPU_state.hh"
#include "GPU_texture.hh"
#include "GPU_viewport.hh"

#include "PRF_profile.hh"

#include "RE_engine.h"

#include "WM_api.hh"
#include "WM_mixar.hh"
#include "WM_stall_monitor.hh"
#include "WM_toolsystem.hh"
#include "WM_types.hh"
#include "wm.hh"
#include "wm_draw.hh"
#include "wm_draw_mixar_glass.hh"
#include "wm_glass_crop.hh"
#include "wm_event_system.hh"
#include "wm_surface.hh"
#include "wm_window.hh"
#include "wm_window_private.hh"

#include "UI_resources.hh"

#include "IMB_colormanagement.hh"

namespace blender {

#ifdef WITH_OPENSUBDIV
#  include "BKE_subsurf.hh"
#endif

#if defined(WIN32) || defined(__APPLE__)
/* Mixar GHOST overlay helper — implemented in GHOST_SystemWin32.cc /
 * GHOST_SystemCocoa.mm. True when the native window is currently shown;
 * false for windows hidden via ShowWindow(SW_HIDE) / orderOut: (minimised
 * Agent Bubble, modal-suppressed floating docks) and for dead handles.
 * Declared extern "C" here to avoid a GHOST header just for this — same
 * pattern as space_agent_bubble.cc. */
extern "C" bool Mixar_WindowIsVisible(void *window_handle);
#endif

/* -------------------------------------------------------------------- */
/** \name Internal Utilities
 * \{ */

/**
 * Return true when the cursor is grabbed and wrapped within a region.
 */
static bool wm_window_grab_warp_region_is_set(const wmWindow *win)
{
  if (ELEM(win->grabcursor, GHOST_kGrabWrap, GHOST_kGrabHide)) {
    GHOST_TGrabCursorMode mode_dummy;
    GHOST_TAxisFlag wrap_axis_dummy;
    GHOST_Rect bounds = {0};
    bool use_software_cursor_dummy = false;

    GHOST_IWindow *ghost_window = static_cast<GHOST_IWindow *>(win->runtime->ghostwin);
    ghost_window->getCursorGrabState(
        mode_dummy, wrap_axis_dummy, bounds, use_software_cursor_dummy);

    if (bounds.getWidth() != 0 || bounds.getHeight() != 0) {
      return true;
    }
  }
  return false;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Draw Paint Cursor
 * \{ */

static void wm_paintcursor_draw(bContext *C, ScrArea *area, ARegion *region)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = CTX_wm_window(C);
  bScreen *screen = WM_window_get_active_screen(win);

  /* Don't draw paint cursors with locked interface. Painting is not possible
   * then, and cursor drawing can use scene data that another thread may be
   * modifying. */
  if (wm->runtime->is_interface_locked) {
    return;
  }

  if (!region->runtime->visible || region != screen->active_region) {
    return;
  }

  for (wmPaintCursor &pc : wm->runtime->paintcursors.items_mutable()) {
    if ((pc.space_type != SPACE_TYPE_ANY) && (area->spacetype != pc.space_type)) {
      continue;
    }

    if (!ELEM(pc.region_type, RGN_TYPE_ANY, region->regiontype)) {
      continue;
    }

    Mixar_StallScope cursor_scope("viewport", "paint_cursor");
    if (pc.poll == nullptr || pc.poll(C)) {
      ui::theme::theme_set(area->spacetype, region->regiontype);

      /* Prevent drawing outside region. */
      GPU_scissor_test(true);
      GPU_scissor(region->winrct.xmin,
                  region->winrct.ymin,
                  BLI_rcti_size_x(&region->winrct) + 1,
                  BLI_rcti_size_y(&region->winrct) + 1);
      /* Reading the cursor location from the operating-system while the cursor is grabbed
       * conflicts with grabbing logic that hides the cursor, then keeps it centered to accumulate
       * deltas without it escaping from the window. In this case we never want to show the actual
       * cursor coordinates so limit reading the cursor location to when the cursor is grabbed and
       * wrapping in a region since this is the case when it would otherwise attempt to draw the
       * cursor outside the view/window. See: #102792. */
      const int *xy = win->runtime->eventstate->xy;
      int xy_buf[2];
      if ((WM_capabilities_flag() & WM_CAPABILITY_CURSOR_WARP) &&
          wm_window_grab_warp_region_is_set(win) &&
          wm_cursor_position_get(win, &xy_buf[0], &xy_buf[1]))
      {
        xy = xy_buf;
      }

      pc.draw(C, xy, win->runtime->eventstate->tablet.tilt, pc.customdata);
      GPU_scissor_test(false);
    }
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Draw Software Cursor
 *
 * Draw the cursor instead of relying on the graphical environment.
 * Needed when setting the cursor position (warping) isn't supported (GHOST/WAYLAND).
 * \{ */

/**
 * Track the state of the last drawn cursor.
 */
static struct {
  int8_t enabled;
  int winid;
  int xy[2];
} g_software_cursor = {
    /*enabled*/ -1,
    /*winid*/ -1,
};

/** Reuse the result from #GHOST_IWindow::getCursorGrabState. */
struct GrabState {
  GHOST_TGrabCursorMode mode;
  GHOST_TAxisFlag wrap_axis;
  GHOST_Rect bounds;
};

static bool wm_software_cursor_needed()
{
  if (g_software_cursor.enabled == -1) [[unlikely]] {
    g_software_cursor.enabled = !(WM_capabilities_flag() & WM_CAPABILITY_CURSOR_WARP);
  }
  return g_software_cursor.enabled;
}

static bool wm_software_cursor_needed_for_window(const wmWindow *win, GrabState *grab_state)
{
  BLI_assert(wm_software_cursor_needed());

  GHOST_IWindow *ghost_window = static_cast<GHOST_IWindow *>(win->runtime->ghostwin);
  if (ghost_window->getCursorVisibility()) {
    /* NOTE: The value in `win->grabcursor` can't be used as it
     * doesn't always match GHOST's value in the case of tablet events. */
    bool use_software_cursor;
    ghost_window->getCursorGrabState(
        grab_state->mode, grab_state->wrap_axis, grab_state->bounds, use_software_cursor);

    if (use_software_cursor) {
      return true;
    }
  }
  return false;
}

static bool wm_software_cursor_motion_test(const wmWindow *win)
{
  return (g_software_cursor.winid != win->winid) ||
         (g_software_cursor.xy[0] != win->runtime->eventstate->xy[0]) ||
         (g_software_cursor.xy[1] != win->runtime->eventstate->xy[1]);
}

static void wm_software_cursor_motion_update(const wmWindow *win)
{

  g_software_cursor.winid = win->winid;
  g_software_cursor.xy[0] = win->runtime->eventstate->xy[0];
  g_software_cursor.xy[1] = win->runtime->eventstate->xy[1];
}

static void wm_software_cursor_motion_clear()
{
  g_software_cursor.winid = -1;
  g_software_cursor.xy[0] = -1;
  g_software_cursor.xy[1] = -1;
}

static void wm_software_cursor_motion_clear_with_window(const wmWindow *win)
{
  if (g_software_cursor.winid == win->winid) {
    wm_software_cursor_motion_clear();
  }
}

static void wm_software_cursor_draw_bitmap(const float system_scale,
                                           const int event_xy[2],
                                           const GHOST_CursorBitmapRef *bitmap)
{
  GPU_blend(GPU_BLEND_ALPHA);

  float gl_matrix[4][4];
  eGPUTextureUsage usage = GPU_TEXTURE_USAGE_GENERAL;
  gpu::Texture *texture = GPU_texture_create_2d("software_cursor",
                                                bitmap->data_size[0],
                                                bitmap->data_size[1],
                                                1,
                                                gpu::TextureFormat::UNORM_8_8_8_8,
                                                usage,
                                                nullptr);
  GPU_texture_update(texture, GPU_DATA_UBYTE, bitmap->data);
  GPU_texture_filter_mode(texture, false);

  GPU_matrix_push();

  /* With RGBA cursors, the cursor will have been generated at the correct size,
   * there is no need to perform additional scaling.
   *
   * NOTE: *technically* if a window spans two output of different scales,
   * we should scale to the output. This use case is currently not accounted for. */
  const int scale = (WM_capabilities_flag() & WM_CAPABILITY_CURSOR_RGBA) ?
                        1 :
                        std::max(1, round_fl_to_int(system_scale));

  unit_m4(gl_matrix);

  gl_matrix[3][0] = event_xy[0] - (bitmap->hot_spot[0] * scale);
  gl_matrix[3][1] = event_xy[1] - ((bitmap->data_size[1] - bitmap->hot_spot[1]) * scale);

  gl_matrix[0][0] = bitmap->data_size[0] * scale;
  gl_matrix[1][1] = bitmap->data_size[1] * scale;

  GPU_matrix_mul(gl_matrix);

  GPUVertFormat *imm_format = immVertexFormat();
  uint pos = GPU_vertformat_attr_add(imm_format, "pos", gpu::VertAttrType::SFLOAT_32_32_32);
  uint texCoord = GPU_vertformat_attr_add(imm_format, "texCoord", gpu::VertAttrType::SFLOAT_32_32);

  /* Use 3D image for correct display of planar tracked images. */
  immBindBuiltinProgram(GPU_SHADER_3D_IMAGE);

  immBindTexture("image", texture);

  immBegin(GPU_PRIM_TRI_FAN, 4);

  immAttr2f(texCoord, 0.0f, 1.0f);
  immVertex3f(pos, 0.0f, 0.0f, 0.0f);

  immAttr2f(texCoord, 1.0f, 1.0f);
  immVertex3f(pos, 1.0f, 0.0f, 0.0f);

  immAttr2f(texCoord, 1.0f, 0.0f);
  immVertex3f(pos, 1.0f, 1.0f, 0.0f);

  immAttr2f(texCoord, 0.0f, 0.0f);
  immVertex3f(pos, 0.0f, 1.0f, 0.0f);

  immEnd();

  immUnbindProgram();

  GPU_matrix_pop();
  GPU_texture_unbind(texture);
  GPU_texture_free(texture);

  GPU_blend(GPU_BLEND_NONE);
}

static void wm_software_cursor_draw_crosshair(const float system_scale, const int event_xy[2])
{
  /* Draw a primitive cross-hair cursor.
   * NOTE: the `win->cursor` could be used for drawing although it's complicated as some cursors
   * are set by the operating-system, where the pixel information isn't easily available. */

  /* The cursor scaled by the "default" size. */
  const float cursor_scale = float(WM_cursor_preferred_logical_size(false)) /
                             float(WM_CURSOR_DEFAULT_LOGICAL_SIZE);
  const float unit = max_ff(system_scale * cursor_scale, 1.0f);
  uint pos = GPU_vertformat_attr_add(immVertexFormat(), "pos", gpu::VertAttrType::SFLOAT_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);

  immUniformColor4f(1, 1, 1, 1);
  {
    const int ofs_line = (8 * unit);
    const int ofs_size = (2 * unit);
    immRectf(pos,
             event_xy[0] - ofs_line,
             event_xy[1] - ofs_size,
             event_xy[0] + ofs_line,
             event_xy[1] + ofs_size);
    immRectf(pos,
             event_xy[0] - ofs_size,
             event_xy[1] - ofs_line,
             event_xy[0] + ofs_size,
             event_xy[1] + ofs_line);
  }
  immUniformColor4f(0, 0, 0, 1);
  {
    const int ofs_line = (7 * unit);
    const int ofs_size = (1 * unit);
    immRectf(pos,
             event_xy[0] - ofs_line,
             event_xy[1] - ofs_size,
             event_xy[0] + ofs_line,
             event_xy[1] + ofs_size);
    immRectf(pos,
             event_xy[0] - ofs_size,
             event_xy[1] - ofs_line,
             event_xy[0] + ofs_size,
             event_xy[1] + ofs_line);
  }
  immUnbindProgram();
}

static void wm_software_cursor_draw(wmWindow *win, const GrabState *grab_state)
{
  int event_xy[2] = {UNPACK2(win->runtime->eventstate->xy)};

  if (grab_state->wrap_axis & GHOST_kAxisX) {
    const int min = grab_state->bounds.l_;
    const int max = grab_state->bounds.r_;
    if (min != max) {
      event_xy[0] = mod_i(event_xy[0] - min, max - min) + min;
    }
  }
  if (grab_state->wrap_axis & GHOST_kAxisY) {
    const int height = WM_window_native_pixel_y(win);
    const int min = height - grab_state->bounds.t_;
    const int max = height - grab_state->bounds.b_;
    if (min != max) {
      event_xy[1] = mod_i(event_xy[1] - max, min - max) + max;
    }
  }

  const float system_scale = WM_window_dpi_get_scale(win);

  GHOST_CursorBitmapRef bitmap = {nullptr};
  GHOST_IWindow *ghost_window = static_cast<GHOST_IWindow *>(win->runtime->ghostwin);
  if (ghost_window->getCursorBitmap(&bitmap) == GHOST_kSuccess) {
    wm_software_cursor_draw_bitmap(system_scale, event_xy, &bitmap);
  }
  else {
    wm_software_cursor_draw_crosshair(system_scale, event_xy);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Post Draw Region on display handlers
 * \{ */

static void wm_region_draw_overlay(bContext *C, const ScrArea *area, ARegion *region)
{
  const wmWindow *win = CTX_wm_window(C);

  wmViewport(&region->winrct);
  ui::theme::theme_set(area->spacetype, region->regiontype);
  region->runtime->type->draw_overlay(C, region);
  wmWindowViewport(win);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Internal Utilities
 * \{ */

static bool wm_draw_region_stereo_set(Main *bmain,
                                      ScrArea *area,
                                      ARegion *region,
                                      eStereoViews sview)
{
  /* We could detect better when stereo is actually needed, by inspecting the
   * image in the image editor and sequencer. */
  if (!ELEM(region->regiontype, RGN_TYPE_WINDOW, RGN_TYPE_PREVIEW)) {
    return false;
  }

  switch (area->spacetype) {
    case SPACE_IMAGE: {
      if (region->regiontype == RGN_TYPE_WINDOW) {
        SpaceImage *sima = area->spacedata.first_as<SpaceImage>();
        sima->iuser.multiview_eye = sview;
        return true;
      }
      break;
    }
    case SPACE_VIEW3D: {
      if (region->regiontype == RGN_TYPE_WINDOW) {
        View3D *v3d = area->spacedata.first_as<View3D>();
        if (v3d->camera && v3d->camera->type == OB_CAMERA) {
          RegionView3D *rv3d = static_cast<RegionView3D *>(region->regiondata);
          RenderEngine *engine = rv3d->view_render ? RE_view_engine_get(rv3d->view_render) :
                                                     nullptr;
          if (engine && !(engine->type->flag & RE_USE_STEREO_VIEWPORT)) {
            return false;
          }

          Camera *cam = id_cast<Camera *>(v3d->camera->data);
          CameraBGImage *bgpic = cam->bg_images.first();
          v3d->multiview_eye = sview;
          if (bgpic) {
            bgpic->iuser.multiview_eye = sview;
          }
          return true;
        }
      }
      break;
    }
    case SPACE_NODE: {
      if (region->regiontype == RGN_TYPE_WINDOW) {
        SpaceNode *snode = area->spacedata.first_as<SpaceNode>();
        if ((snode->flag & SNODE_BACKDRAW) && ED_node_is_compositor(snode)) {
          Image *ima = BKE_image_ensure_viewer(bmain, IMA_TYPE_COMPOSITE, "Viewer Node");
          ima->eye = sview;
          return true;
        }
      }
      break;
    }
    case SPACE_SEQ: {
      SpaceSeq *sseq = area->spacedata.first_as<SpaceSeq>();
      sseq->multiview_eye = sview;

      if (region->regiontype == RGN_TYPE_PREVIEW) {
        return true;
      }
    }
  }

  return false;
}

static void wm_region_test_gizmo_do_draw(bContext *C,
                                         ScrArea *area,
                                         ARegion *region,
                                         bool tag_redraw)
{
  if (region->runtime->gizmo_map == nullptr) {
    return;
  }

  wmGizmoMap *gzmap = region->runtime->gizmo_map;
  for (wmGizmoGroup &gzgroup : *WM_gizmomap_group_list(gzmap)) {
    if (tag_redraw && (gzgroup.type->flag & WM_GIZMOGROUPTYPE_VR_REDRAWS)) {
      ScrArea *ctx_area = CTX_wm_area(C);
      ARegion *ctx_region = CTX_wm_region(C);

      CTX_wm_area_set(C, area);
      CTX_wm_region_set(C, region);

      if (WM_gizmo_group_type_poll(C, gzgroup.type)) {
        ED_region_tag_redraw_editor_overlays(region);
      }

      /* Reset. */
      CTX_wm_area_set(C, ctx_area);
      CTX_wm_region_set(C, ctx_region);
    }

    for (wmGizmo &gz : gzgroup.gizmos) {
      if (gz.do_draw) {
        if (tag_redraw) {
          ED_region_tag_redraw_editor_overlays(region);
        }
        gz.do_draw = false;
      }
    }
  }
}

static void wm_region_test_render_do_draw(bContext *C,
                                          wmWindow *win,
                                          ScrArea *area,
                                          ARegion *region)
{
  /* Tag region for redraw from render engine preview running inside of it. */
  if (area->spacetype == SPACE_VIEW3D && region->regiontype == RGN_TYPE_WINDOW) {
    RegionView3D *rv3d = static_cast<RegionView3D *>(region->regiondata);
    RenderEngine *engine = rv3d->view_render ? RE_view_engine_get(rv3d->view_render) : nullptr;
    GPUViewport *viewport = WM_draw_region_get_viewport(region);

    if (engine && (engine->flag & RE_ENGINE_DO_DRAW)) {
      View3D *v3d = area->spacedata.first_as<View3D>();
      rcti border_rect;

      /* Only a pending engine update needs the evaluated render border.
       * UI-only windows and idle regions need no graph lookup. */
      Scene *scene = WM_window_get_active_scene(win);
      ViewLayer *view_layer = WM_window_get_active_view_layer(win);
      Depsgraph *depsgraph = BKE_scene_ensure_depsgraph(CTX_data_main(C), scene, view_layer);
      if (ED_view3d_calc_render_border(scene, depsgraph, v3d, region, &border_rect)) {
        ED_region_tag_redraw_partial(region, &border_rect, false);
      }
      else {
        ED_region_tag_redraw_no_rebuild(region);
      }

      engine->flag &= ~RE_ENGINE_DO_DRAW;
    }
    else if (viewport && GPU_viewport_do_update(viewport)) {
      ED_region_tag_redraw_no_rebuild(region);
    }
  }
}

#ifdef WITH_XR_OPENXR
static void wm_region_test_xr_do_draw(const wmWindowManager *wm,
                                      const ScrArea *area,
                                      ARegion *region)
{
  if ((area->spacetype == SPACE_VIEW3D) && (region->regiontype == RGN_TYPE_WINDOW)) {
    if (ED_view3d_is_region_xr_mirror_active(
            wm, static_cast<const View3D *>(area->spacedata.first_), region))
    {
      ED_region_tag_redraw_no_rebuild(region);
    }
  }
}
#endif

static bool wm_region_use_viewport_by_type(short space_type, short region_type)
{
  return (ELEM(space_type, SPACE_VIEW3D, SPACE_IMAGE, SPACE_NODE) &&
          region_type == RGN_TYPE_WINDOW) ||
         ((space_type == SPACE_SEQ) && ELEM(region_type, RGN_TYPE_PREVIEW, RGN_TYPE_WINDOW));
}

bool WM_region_use_viewport(ScrArea *area, ARegion *region)
{
  return wm_region_use_viewport_by_type(area->spacetype, region->regiontype);
}

static const char *wm_area_name(const ScrArea *area)
{
#define SPACE_NAME(space) \
  case space: { \
    return #space; \
  }
  switch (eSpace_Type(area->spacetype)) {
    SPACE_NAME(SPACE_EMPTY);
    SPACE_NAME(SPACE_VIEW3D);
    SPACE_NAME(SPACE_GRAPH);
    SPACE_NAME(SPACE_OUTLINER);
    SPACE_NAME(SPACE_PROPERTIES);
    SPACE_NAME(SPACE_FILE);
    SPACE_NAME(SPACE_IMAGE);
    SPACE_NAME(SPACE_INFO);
    SPACE_NAME(SPACE_SEQ);
    SPACE_NAME(SPACE_TEXT);
    SPACE_NAME(SPACE_ACTION);
    SPACE_NAME(SPACE_NLA);
    SPACE_NAME(SPACE_SCRIPT);
    SPACE_NAME(SPACE_NODE);
    SPACE_NAME(SPACE_CONSOLE);
    SPACE_NAME(SPACE_USERPREF);
    SPACE_NAME(SPACE_PROJECT);
    SPACE_NAME(SPACE_CLIP);
    SPACE_NAME(SPACE_TOPBAR);
    SPACE_NAME(SPACE_STATUSBAR);
    SPACE_NAME(SPACE_SPREADSHEET);
    SPACE_NAME(SPACE_MIXIE);
    SPACE_NAME(SPACE_MIXIE_CHAT_DEPRECATED);
    SPACE_NAME(SPACE_AGENT_BUBBLE);
    SPACE_NAME(SPACE_MIXAR_LAYERS);
    SPACE_NAME(SPACE_MIXAR_PROPERTIES);
    SPACE_NAME(SPACE_MIXAR_ASSETS);

    SPACE_NAME(SPACE_BAKING);
    SPACE_NAME(SPACE_TEXTURE_SETS);
  }
#undef SPACE_NAME

  return "Unknown Space";
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Window Drawing (Draw All)
 *
 * Reference method, draw all each time.
 * \{ */

struct WindowDrawCB {
  WindowDrawCB *next, *prev;

  void (*draw)(const wmWindow *win, void *customdata);
  void *customdata;
};

void *WM_draw_cb_activate(wmWindow *win,
                          void (*draw)(const wmWindow *win, void *customdata),
                          void *customdata)
{
  WindowDrawCB *wdc = MEM_new_zeroed<WindowDrawCB>("WindowDrawCB");

  BLI_addtail(&win->runtime->drawcalls, wdc);
  wdc->draw = draw;
  wdc->customdata = customdata;

  return wdc;
}

void WM_draw_cb_exit(wmWindow *win, void *handle)
{
  for (WindowDrawCB &wdc : win->runtime->drawcalls) {
    if (&wdc == static_cast<WindowDrawCB *>(handle)) {
      BLI_remlink(&win->runtime->drawcalls, &wdc);
      MEM_delete(&wdc);
      return;
    }
  }
}

static void wm_draw_callbacks(wmWindow *win)
{
  /* Allow callbacks to remove themselves. */
  for (WindowDrawCB &wdc : win->runtime->drawcalls.items_mutable()) {
    wdc.draw(win, wdc.customdata);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Region Drawing
 *
 * Each region draws into its own frame-buffer, which is then blit on the
 * window draw buffer. This helps with fast redrawing if only some regions
 * change. It also means we can share a single context for multiple windows,
 * so that for example VAOs can be shared between windows.
 * \{ */

static void wm_draw_region_buffer_free(ARegion *region)
{
  if (region->runtime->draw_buffer) {
    if (region->runtime->draw_buffer->viewport) {
      GPU_viewport_free(region->runtime->draw_buffer->viewport);
    }
    if (region->runtime->draw_buffer->offscreen) {
      GPU_offscreen_free(region->runtime->draw_buffer->offscreen);
    }

    MEM_delete(region->runtime->draw_buffer);
    region->runtime->draw_buffer = nullptr;
  }
}

static void wm_draw_offscreen_texture_parameters(GPUOffScreen *offscreen)
{
  /* Setup offscreen color texture for drawing. */
  gpu::Texture *texture = GPU_offscreen_color_texture(offscreen);

  /* No mipmaps or filtering. */
  GPU_texture_mipmap_mode(texture, false, false);
}

static gpu::TextureFormat get_hdr_framebuffer_format(const Scene *scene)
{
  bool use_float = false;

  if (scene && (IMB_colormanagement_display_is_hdr(&scene->display_settings,
                                                   scene->view_settings.view_transform) ||
                IMB_colormanagement_display_is_wide_gamut(&scene->display_settings,
                                                          scene->view_settings.view_transform)))
  {
    use_float = GPU_hdr_support();
  }
  gpu::TextureFormat desired_format = (use_float) ? gpu::TextureFormat::SFLOAT_16_16_16_16 :
                                                    gpu::TextureFormat::UNORM_8_8_8_8;
  return desired_format;
}

static void wm_draw_region_buffer_create(Scene *scene,
                                         ARegion *region,
                                         bool stereo,
                                         bool use_viewport)
{

  /* Determine desired offscreen format depending on HDR availability. */
  gpu::TextureFormat desired_format = get_hdr_framebuffer_format(scene);

  if (region->runtime->draw_buffer) {
    if (region->runtime->draw_buffer->stereo != stereo) {
      /* Free draw buffer on stereo changes. */
      wm_draw_region_buffer_free(region);
    }
    else {
      /* Free offscreen buffer on size changes. Viewport auto resizes. */
      GPUOffScreen *offscreen = region->runtime->draw_buffer->offscreen;
      if (offscreen && (GPU_offscreen_width(offscreen) != region->winx ||
                        GPU_offscreen_height(offscreen) != region->winy ||
                        GPU_offscreen_format(offscreen) != desired_format))
      {
        wm_draw_region_buffer_free(region);
      }
    }
  }

  if (!region->runtime->draw_buffer) {
    if (use_viewport) {
      /* Allocate viewport which includes an off-screen buffer with depth multi-sample, etc. */
      region->runtime->draw_buffer = MEM_new_zeroed<wmDrawBuffer>("wmDrawBuffer");
      region->runtime->draw_buffer->viewport = stereo ? GPU_viewport_stereo_create() :
                                                        GPU_viewport_create();
    }
    else {
      /* Allocate off-screen buffer if it does not exist. This one has no
       * depth or multi-sample buffers. 3D view creates its own buffers with
       * the data it needs. */
      GPUOffScreen *offscreen = GPU_offscreen_create(region->winx,
                                                     region->winy,
                                                     false,
                                                     desired_format,
                                                     GPU_TEXTURE_USAGE_SHADER_READ,
                                                     true,
                                                     nullptr);
      if (!offscreen) {
        WM_global_report(RPT_ERROR, "Region could not be drawn!");
        return;
      }

      wm_draw_offscreen_texture_parameters(offscreen);

      region->runtime->draw_buffer = MEM_new_zeroed<wmDrawBuffer>("wmDrawBuffer");
      region->runtime->draw_buffer->offscreen = offscreen;
    }

    region->runtime->draw_buffer->bound_view = -1;
    region->runtime->draw_buffer->stereo = stereo;
  }
}

/* MIXAR-2231: returns false when the region's viewport textures could not be allocated. The
 * region's draw buffer is freed then and the caller must not draw the region this time. */
static bool wm_draw_region_bind(ARegion *region, int view)
{
  if (!region->runtime->draw_buffer) {
    return true;
  }

  if (region->runtime->draw_buffer->viewport) {
    GPU_viewport_bind(region->runtime->draw_buffer->viewport, view, &region->winrct);
    /* MIXAR-2231 begin */
    /* A viewport texture failed to allocate (Vulkan out of device memory, or a size the device
     * rejects): drawing the region would hand null textures to the draw manager. Release the
     * region's GPU resources, which may let the retry on the next redraw succeed, and report it
     * once per streak instead of every frame. */
    static bool alloc_failure_reported = false;
    if (GPU_viewport_color_texture(region->runtime->draw_buffer->viewport, 0) == nullptr) {
      GPU_viewport_unbind(region->runtime->draw_buffer->viewport);
      wm_draw_region_buffer_free(region);
      if (!alloc_failure_reported) {
        alloc_failure_reported = true;
        WM_global_report(RPT_ERROR, "Region could not be drawn!");
      }
      return false;
    }
    alloc_failure_reported = false;
    /* MIXAR-2231 end */
  }
  else {
    GPU_offscreen_bind(region->runtime->draw_buffer->offscreen, false);

    /* For now scissor is expected by region drawing, we could disable it
     * and do the enable/disable in the specific cases that setup scissor. */
    GPU_scissor_test(true);
    GPU_scissor(0, 0, region->winx, region->winy);
  }

  region->runtime->draw_buffer->bound_view = view;
  return true;
}

static void wm_draw_region_unbind(ARegion *region)
{
  if (!region->runtime->draw_buffer) {
    return;
  }

  region->runtime->draw_buffer->bound_view = -1;

  if (region->runtime->draw_buffer->viewport) {
    GPU_viewport_unbind(region->runtime->draw_buffer->viewport);
  }
  else {
    GPU_scissor_test(false);
    GPU_offscreen_unbind(region->runtime->draw_buffer->offscreen, false);
  }
}

static void wm_draw_region_blit(ARegion *region, int view, const bool preserve_alpha)
{
  if (!region->runtime->draw_buffer) {
    return;
  }

  if (view == -1) {
    /* Non-stereo drawing. */
    view = 0;
  }
  else if (view > 0) {
    if (region->runtime->draw_buffer->viewport == nullptr) {
      /* Region does not need stereo or failed to allocate stereo buffers. */
      view = 0;
    }
  }

  /* Regions are copied in without blending, so without this, the region's own alpha would land in
   * the window's frame-buffer. That matters for client-side-decorated windows for rounded corners:
   * viewports are transparent where nothing was rendered, leading to un-wanted transparency.
   *
   * Everything else drawn into the window blends with #GPU_BLEND_ALPHA which leaves an opaque
   * destination opaque, so masking here is enough to keep the window opaque for the whole frame,
   * see #WM_window_csd_draw_corner_mask. */
  /* Mixar's island and pill need the region alpha on every present: native
   * frost uses it on macOS/Wayland, and the Windows/X11 host backdrop is
   * composited UNDER these pixels. Masking alpha leaves the transparent clear
   * on Metal (hiding the controls) or stale opaque coverage on other paths. */
  GPU_color_mask(true, true, true, preserve_alpha);

  if (region->runtime->draw_buffer->viewport) {
    GPU_viewport_draw_to_screen(region->runtime->draw_buffer->viewport, view, &region->winrct);
  }
  else {
    GPU_offscreen_draw_to_screen(
        region->runtime->draw_buffer->offscreen, region->winrct.xmin, region->winrct.ymin);
  }

  GPU_color_mask(true, true, true, true);
}

gpu::Texture *wm_draw_region_texture(ARegion *region, int view)
{
  if (!region->runtime->draw_buffer) {
    return nullptr;
  }

  GPUViewport *viewport = region->runtime->draw_buffer->viewport;
  if (viewport) {
    return GPU_viewport_color_texture(viewport, view);
  }
  return GPU_offscreen_color_texture(region->runtime->draw_buffer->offscreen);
}

void wm_draw_region_blend(ARegion *region, int view, bool blend)
{
  if (!region->runtime->draw_buffer) {
    return;
  }

  /* Alpha is always 1, except when blend timer is running. */
  float alpha = ED_region_blend_alpha(region);
  if (alpha <= 0.0f) {
    return;
  }

  if (!blend) {
    alpha = 1.0f;
  }

  /* #wmOrtho for the screen has this same offset. */
  const float halfx = GLA_PIXEL_OFS / (BLI_rcti_size_x(&region->winrct) + 1);
  const float halfy = GLA_PIXEL_OFS / (BLI_rcti_size_y(&region->winrct) + 1);

  rcti rect_geo = region->winrct;
  if (blend) {
    ED_region_blend_rect(region, &rect_geo);
  }
  rect_geo.xmax += 1;
  rect_geo.ymax += 1;

  rctf rect_tex;
  rect_tex.xmin = halfx;
  rect_tex.ymin = halfy;
  rect_tex.xmax = 1.0f + halfx;
  rect_tex.ymax = 1.0f + halfy;

  if (RGN_ALIGN_ENUM_FROM_MASK(region->alignment) == RGN_ALIGN_RIGHT) {
    rect_tex.xmax *= alpha;
  }
  else if (RGN_ALIGN_ENUM_FROM_MASK(region->alignment) == RGN_ALIGN_LEFT) {
    rect_tex.xmin += 1.0f - alpha;
  }
  else if (RGN_ALIGN_ENUM_FROM_MASK(region->alignment) == RGN_ALIGN_TOP) {
    rect_tex.ymax *= alpha;
  }
  else if (RGN_ALIGN_ENUM_FROM_MASK(region->alignment) == RGN_ALIGN_BOTTOM) {
    rect_tex.ymin += 1.0f - alpha;
  }

  /* Not the same layout as #rctf/#rcti. */
  const float rectt[4] = {rect_tex.xmin, rect_tex.ymin, rect_tex.xmax, rect_tex.ymax};
  const float rectg[4] = {
      float(rect_geo.xmin), float(rect_geo.ymin), float(rect_geo.xmax), float(rect_geo.ymax)};

  if (blend) {
    /* Regions drawn off-screen have pre-multiplied alpha. */
    GPU_blend(GPU_BLEND_ALPHA_PREMULT);
  }

  /* Setup actual texture. */
  gpu::Texture *texture = wm_draw_region_texture(region, view);

  gpu::Shader *shader = GPU_shader_get_builtin_shader(GPU_SHADER_2D_IMAGE_RECT_COLOR);
  GPU_shader_bind(shader);

  int color_loc = GPU_shader_get_builtin_uniform(shader, GPU_UNIFORM_COLOR);
  int rect_tex_loc = GPU_shader_get_uniform(shader, "rect_icon");
  int rect_geo_loc = GPU_shader_get_uniform(shader, "rect_geom");
  int texture_bind_loc = GPU_shader_get_sampler_binding(shader, "image");

  GPU_texture_bind(texture, texture_bind_loc);

  GPU_shader_uniform_float_ex(shader, rect_tex_loc, 4, 1, rectt);
  GPU_shader_uniform_float_ex(shader, rect_geo_loc, 4, 1, rectg);
  GPU_shader_uniform_float_ex(shader, color_loc, 4, 1, float4{alpha, alpha, alpha, alpha});

  gpu::Batch *quad = GPU_batch_preset_quad();
  GPU_batch_set_shader(quad, shader);
  GPU_batch_draw(quad);

  GPU_texture_unbind(texture);

  if (blend) {
    GPU_blend(GPU_BLEND_NONE);
  }
}

GPUViewport *WM_draw_region_get_viewport(ARegion *region)
{
  if (!region->runtime->draw_buffer) {
    return nullptr;
  }

  GPUViewport *viewport = region->runtime->draw_buffer->viewport;
  return viewport;
}

GPUViewport *WM_draw_region_get_bound_viewport(ARegion *region)
{
  if (!region->runtime->draw_buffer || region->runtime->draw_buffer->bound_view == -1) {
    return nullptr;
  }

  GPUViewport *viewport = region->runtime->draw_buffer->viewport;
  return viewport;
}

/* Mixar: breadcrumb name for a region draw, e.g. "VIEW_3D/WINDOW". */
static void wm_draw_stall_name(const ScrArea *area, const ARegion *region, char *r_name, size_t len)
{
  const char *space = "SCREEN";
  if (area) {
    const SpaceType *st = BKE_spacetype_from_id(area->spacetype);
    space = st ? st->name : "?";
  }
  const char *region_name = "?";
  RNA_enum_identifier(rna_enum_region_type_items, region->regiontype, &region_name);
  BLI_snprintf(r_name, len, "%s/%s", space, region_name);
}

/* Mixar: a region whose draw a draw lock skipped (a render job reading the scene, a bake,
 * #BKE_spacedata_draw_locks) still has its `do_draw` cleared below, so it would keep whatever its
 * buffer held until something tags it again: for a freshly created viewport buffer that is
 * black, for the whole render. Remember such regions and tag them once the lock is gone
 * (#wm_draw_update_test_window). Pointers are only compared, never dereferenced, so a region
 * freed meanwhile costs nothing; past a bound, entries no screen still owns are pruned. */
static Set<const ARegion *> &wm_draw_lock_skipped_regions()
{
  static Set<const ARegion *> regions;
  return regions;
}

static bool wm_draw_region_draw_locked(const ARegion &region)
{
  return region.runtime->type && region.runtime->type->do_lock;
}

static void wm_draw_note_lock_skipped(const ARegion &region, const bool locked)
{
  if (!locked) {
    return;
  }
  Set<const ARegion *> &regions = wm_draw_lock_skipped_regions();
  if (regions.size() >= 64) {
    /* Drop regions freed since they were noted (area closes, screen changes), never a live
     * one that is still waiting for its redraw. */
    Set<const ARegion *> live;
    for (const bScreen &screen : G_MAIN->screens) {
      for (const ARegion &screen_region : screen.regionbase) {
        live.add(&screen_region);
      }
      for (const ScrArea &area : screen.areabase) {
        for (const ARegion &area_region : area.regionbase) {
          live.add(&area_region);
        }
      }
    }
    regions.remove_if([&](const ARegion *noted) { return !live.contains(noted); });
  }
  regions.add(&region);
}

static void wm_draw_retag_after_draw_lock(ARegion &region)
{
  Set<const ARegion *> &regions = wm_draw_lock_skipped_regions();
  if (regions.is_empty() || wm_draw_region_draw_locked(region)) {
    return;
  }
  if (regions.remove(&region)) {
    ED_region_tag_redraw(&region);
  }
}

static void wm_draw_area_offscreen(bContext *C, wmWindow *win, ScrArea *area, bool stereo)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  Main *bmain = CTX_data_main(C);

  CTX_wm_area_set(C, area);
  GPU_debug_group_begin(wm_area_name(area));

  bool is_any_region_drawn = false;

  /* Compute UI layouts for dynamically size regions. */
  for (ARegion &region : area->regionbase) {
    if (region.flag & RGN_FLAG_POLL_FAILED) {
      continue;
    }
    /* Dynamic region may have been flagged as too small because their size on init is 0.
     * ARegion.visible is false then, as expected. The layout should still be created then, so
     * the region size can be updated (it may turn out to be not too small then). */
    const bool ignore_visibility = (region.flag & RGN_FLAG_DYNAMIC_SIZE) &&
                                   (region.flag & RGN_FLAG_TOO_SMALL) &&
                                   !(region.flag & RGN_FLAG_HIDDEN);

    if ((region.runtime->visible || ignore_visibility) && region.runtime->do_draw &&
        region.runtime->type && region.runtime->type->layout)
    {
      /* Call space-level pre-draw callback if this is the first region to be laid out. */
      if (!is_any_region_drawn) {
        if (area->type->draw_pre) {
          area->type->draw_pre(C, area);
        }
        is_any_region_drawn = true;
      }

      CTX_wm_region_set(C, &region);
      {
        char stall_name[64];
        wm_draw_stall_name(area, &region, stall_name, sizeof(stall_name));
        Mixar_StallScope stall_scope("layout", stall_name);
        ED_region_do_layout(C, &region);
      }
      CTX_wm_region_set(C, nullptr);
    }
  }

  ED_area_update_region_sizes(wm, win, area);

  if (area->flag & AREA_FLAG_ACTIVE_TOOL_UPDATE) {
    if ((1 << area->spacetype) & WM_TOOLSYSTEM_SPACE_MASK) {
      WM_toolsystem_update_from_context(
          C, CTX_wm_workspace(C), CTX_data_scene(C), CTX_data_view_layer(C), area);
    }
    area->flag &= ~AREA_FLAG_ACTIVE_TOOL_UPDATE;
  }

  /* Then do actual drawing of regions. */
  for (ARegion &region : area->regionbase) {
    if (!region.runtime->visible || !region.runtime->do_draw) {
      continue;
    }

    /* Call space-level pre-draw callback if it wasn't called yet, which can happen when none of
     * the regions had a layout callback. */
    if (!is_any_region_drawn) {
      if (area->type->draw_pre) {
        area->type->draw_pre(C, area);
      }
      is_any_region_drawn = true;
    }

    CTX_wm_region_set(C, &region);
    bool use_viewport = WM_region_use_viewport(area, &region);
    /* The lock is toggled from the job thread: sample it on both sides of the draw. */
    bool draw_locked = wm_draw_region_draw_locked(region);

    char stall_name[64];
    wm_draw_stall_name(area, &region, stall_name, sizeof(stall_name));
    Mixar_StallScope stall_scope("draw", stall_name);

    GPU_debug_group_begin(use_viewport ? "Viewport" : "ARegion");

    if (stereo && wm_draw_region_stereo_set(bmain, area, &region, STEREO_LEFT_ID)) {
      Scene *scene = WM_window_get_active_scene(win);
      wm_draw_region_buffer_create(scene, &region, true, use_viewport);

      for (int view = 0; view < 2; view++) {
        eStereoViews sview;
        if (view == 0) {
          sview = STEREO_LEFT_ID;
        }
        else {
          sview = STEREO_RIGHT_ID;
          wm_draw_region_stereo_set(bmain, area, &region, sview);
        }

        /* MIXAR-2231: skip a region whose viewport textures failed to allocate. Its draw buffer
         * is gone then, so the other eye must not draw either. */
        if (!wm_draw_region_bind(&region, view)) {
          break;
        }
        ED_region_do_draw(C, &region);
        wm_draw_region_unbind(&region);
      }
      if (use_viewport && region.runtime->draw_buffer) {
        GPUViewport *viewport = region.runtime->draw_buffer->viewport;
        GPU_viewport_stereo_composite(viewport, win->stereo3d_format);
      }
    }
    else {
      wm_draw_region_stereo_set(bmain, area, &region, STEREO_LEFT_ID);
      Scene *scene = WM_window_get_active_scene(win);
      wm_draw_region_buffer_create(scene, &region, false, use_viewport);
      /* MIXAR-2231: skip a region whose viewport textures failed to allocate. */
      if (wm_draw_region_bind(&region, 0)) {
        ED_region_do_draw(C, &region);
        wm_draw_region_unbind(&region);
      }
    }

    GPU_debug_group_end();

    draw_locked |= wm_draw_region_draw_locked(region);
    wm_draw_note_lock_skipped(region, draw_locked);
    region.runtime->do_draw = 0;

    region.runtime->post_block_layout_fns.clear();

    /* Clear temporary update flag. */
    region.flag &= ~RGN_FLAG_SEARCH_FILTER_UPDATE;

    CTX_wm_region_set(C, nullptr);
  }

  /* Call space-level post-draw callback, but only if there was at least one region drawn. */
  if (is_any_region_drawn && area->type->draw_post) {
    area->type->draw_post(C, area);
  }

  CTX_wm_area_set(C, nullptr);

  GPU_debug_group_end();
}

static void wm_draw_window_offscreen(bContext *C, wmWindow *win, bool stereo)
{
  bScreen *screen = WM_window_get_active_screen(win);

  /* Draw screen areas into their own frame buffer. Status bar and spreadsheet is drawn
   * last, because mesh and memory usage statistics are affected by drawing of other
   * editors like the 3D viewport. */
  ED_screen_areas_iter (win, screen, area) {
    if (!ELEM(area->spacetype, SPACE_STATUSBAR, SPACE_SPREADSHEET)) {
      wm_draw_area_offscreen(C, win, area, stereo);
    }
  }
  ED_screen_areas_iter (win, screen, area) {
    if (ELEM(area->spacetype, SPACE_STATUSBAR, SPACE_SPREADSHEET)) {
      wm_draw_area_offscreen(C, win, area, stereo);
    }
  }

  /* Draw menus into their own frame-buffer. */
  for (ARegion &region : screen->regionbase) {
    if (!region.runtime->visible) {
      continue;
    }
    CTX_wm_region_popup_set(C, &region);

    GPU_debug_group_begin("Menu");

    if (region.runtime->type && region.runtime->type->layout) {
      /* UI code reads the OpenGL state, but we have to refresh
       * the UI layout beforehand in case the menu size changes. */
      wmViewport(&region.winrct);
      region.runtime->type->layout(C, &region);
    }

    Scene *scene = WM_window_get_active_scene(win);
    wm_draw_region_buffer_create(scene, &region, false, false);
    wm_draw_region_bind(&region, 0);
    GPU_clear_color(0.0f, 0.0f, 0.0f, 0.0f);
    {
      char stall_name[64];
      wm_draw_stall_name(nullptr, &region, stall_name, sizeof(stall_name));
      Mixar_StallScope stall_scope("draw", stall_name);
      ED_region_do_draw(C, &region);
    }
    wm_draw_region_unbind(&region);

    GPU_debug_group_end();

    region.runtime->do_draw = 0;
    CTX_wm_region_popup_set(C, nullptr);
  }
}

static void wm_draw_window_onscreen(bContext *C, wmWindow *win, int view)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  bScreen *screen = WM_window_get_active_screen(win);

  /* Restore screen context after drawing. Especially important for when this is called for drawing
   * to an offscreen buffer (see #WM_window_pixels_read_from_offscreen()) from operators or other
   * handlers. */
  ScrArea *restore_area = CTX_wm_area(C);
  ARegion *restore_region = CTX_wm_region(C);
  BLI_SCOPED_DEFER([&] {
    CTX_wm_area_set(C, restore_area);
    CTX_wm_region_set(C, restore_region);
  });

  GPU_debug_group_begin("Window Redraw");

  /* Draw into the window frame-buffer, in full window coordinates. */
  wmWindowViewport(win);

/* We draw on all pixels of the windows so we don't need to clear them before.
 * Actually this is only a problem when resizing the window.
 * If it becomes a problem we should clear only when window size changes. */
#if 0
  GPU_clear_color(0, 0, 0, 0);
#endif

  /* Blit non-overlapping area regions. */
  ED_screen_areas_iter (win, screen, area) {
    view3d_scenes_drawer_draw_background(area);
    for (ARegion &region : area->regionbase) {
      if (!region.runtime->visible) {
        continue;
      }

      if (region.overlap == false) {
        /* Blit from off-screen buffer. */
        wm_draw_region_blit(&region, view, area->spacetype == SPACE_AGENT_BUBBLE);
      }
    }
  }

  /* Draw overlays and paint cursors. */
  ED_screen_areas_iter (win, screen, area) {
    for (ARegion &region : area->regionbase) {
      if (!region.runtime->visible) {
        continue;
      }
      const bool do_paint_cursor = (wm->runtime->paintcursors.first() &&
                                    &region == screen->active_region);
      const bool do_draw_overlay = (region.runtime->type && region.runtime->type->draw_overlay);
      if (!(do_paint_cursor || do_draw_overlay)) {
        continue;
      }

      CTX_wm_area_set(C, area);
      CTX_wm_region_set(C, &region);
      if (do_draw_overlay) {
        wm_region_draw_overlay(C, area, &region);
      }
      if (do_paint_cursor) {
        wm_paintcursor_draw(C, area, &region);
      }
      CTX_wm_region_set(C, nullptr);
      CTX_wm_area_set(C, nullptr);
    }
  }
  wmWindowViewport(win);

  /* Blend in overlapping area regions. */
  ED_screen_areas_iter (win, screen, area) {
    for (ARegion &region : area->regionbase) {
      if (!region.runtime->visible) {
        continue;
      }
      if (region.overlap) {
        wm_draw_region_blend(&region, 0, true);
      }
    }
  }

  /* After area regions so we can do area 'overlay' drawing. */
  ui::theme::theme_set(0, 0);
  ED_screen_draw_edges(win);

  /* Needs zero offset here or it looks blurry. #128112. */
  wmWindowViewport_ex(win, 0.0f);

  wm_draw_callbacks(win);
  wmWindowViewport(win);

  /* Always draw, not only when screen tagged. */
  if (win->runtime->gesture.first_) {
    wm_gesture_draw(win);
    wmWindowViewport(win);
  }

  /* Blend in floating regions (menus). */
  for (ARegion &region : screen->regionbase) {
    if (!region.runtime->visible) {
      continue;
    }
    wm_draw_region_blend(&region, 0, true);
  }

  /* Needs pixel coords in screen. */
  if (wm->runtime->drags.first_) {
    wm_drags_draw(C, win);
    wmWindowViewport(win);
  }

  if (wm_software_cursor_needed()) {
    GrabState grab_state;
    if (wm_software_cursor_needed_for_window(win, &grab_state)) {
      wm_software_cursor_draw(win, &grab_state);
      wm_software_cursor_motion_update(win);
    }
    else {
      /* Checking the window is needed so one window doesn't clear the cursor state of another. */
      wm_software_cursor_motion_clear_with_window(win);
    }
  }

  GPU_debug_group_end();
}

#if defined(WIN32) || defined(__linux__)
/* Inspect dirty regions before offscreen rendering consumes their tags. A
 * screen-wide or composite-only repaint has no trustworthy damage bounds. */
bool wm_glass_damage(wmWindowManager *wm, wmWindow *win, const GlassCrop &crop, bool &transient)
{
  bScreen *screen = WM_window_get_active_screen(win);
  transient = screen->do_draw_gesture || screen->do_draw_drag || screen->do_draw_paintcursor ||
              !screen->regionbase.is_empty() || !win->runtime->drawcalls.is_empty() ||
              win->runtime->gesture.first_ || wm->runtime->drags.first_ || wm_software_cursor_needed();
  if (transient || screen->do_draw) {
    return true;
  }
  bool tagged = false;
  ED_screen_areas_iter (win, screen, area) {
    for (const ARegion &region : area->regionbase) {
      if (!region.runtime->visible || !region.runtime->do_draw) {
        continue;
      }
      tagged = true;
      const rcti &r = region.winrct;
      if (crop.intersects(r.xmin, r.ymin, r.xmax, r.ymax)) {
        return true;
      }
    }
  }
  return !tagged;
}
#endif

static void wm_draw_window(bContext *C, wmWindow *win)
{
  PRF_scope(ProfileCategory::Draw);
  Mixar_StallScope stall_scope("window", WM_window_get_active_screen(win)->id.name + 2);
  GPU_context_begin_frame(static_cast<GPUContext *>(win->runtime->gpuctx));

  bScreen *screen = WM_window_get_active_screen(win);
  bool stereo = WM_stereo3d_enabled(win, false);

#ifdef WITH_GHOST_CSD
  if (WM_window_csd_is_active()) {
    /* Title bar. */
    if (WM_window_is_csd(win)) {
      WM_window_csd_draw_titlebar(win);
    }
    else {
      /* Full-screen windows draw no decorations, so nothing above clears the frame-buffer.
       * Their alpha channel still has to be made opaque, see #WM_window_csd_clear_alpha. */
      WM_window_csd_clear_alpha(win);
    }
  }
#endif

  /* Draw area regions into their own frame-buffer. This way we can redraw
   * the areas that need it, and blit the rest from existing frame-buffers. */
#if defined(WIN32) || defined(__linux__)
  wm_glass_begin(CTX_wm_manager(C), win);
#endif
  wm_draw_window_offscreen(C, win, stereo);

  /* Now we draw into the window frame-buffer, in full window coordinates. */
  if (!stereo) {
    /* Regular mono drawing. */
    wm_draw_window_onscreen(C, win, -1);
  }
  else if (win->stereo3d_format->display_mode == S3D_DISPLAY_PAGEFLIP) {
    /* For page-flip we simply draw to both back buffers. */
    GPU_backbuffer_bind(GPU_BACKBUFFER_RIGHT);
    wm_draw_window_onscreen(C, win, 1);

    GPU_backbuffer_bind(GPU_BACKBUFFER_LEFT);
    wm_draw_window_onscreen(C, win, 0);
  }
  else if (ELEM(win->stereo3d_format->display_mode, S3D_DISPLAY_ANAGLYPH, S3D_DISPLAY_INTERLACE)) {
    /* For anaglyph and interlace, we draw individual regions with
     * stereo frame-buffers using different shaders. */
    wm_draw_window_onscreen(C, win, -1);
  }
  else {
    /* Determine desired offscreen format depending on HDR availability. */
    gpu::TextureFormat desired_format = get_hdr_framebuffer_format(
        WM_window_get_active_scene(win));

    /* For side-by-side and top-bottom, we need to render each view to an
     * an off-screen texture and then draw it. This used to happen for all
     * stereo methods, but it's less efficient than drawing directly. */
    const int2 win_size = WM_window_native_pixel_size(win);
    GPUOffScreen *offscreen = GPU_offscreen_create(win_size[0],
                                                   win_size[1],
                                                   false,
                                                   desired_format,
                                                   GPU_TEXTURE_USAGE_SHADER_READ,
                                                   false,
                                                   nullptr);

    if (offscreen) {
      gpu::Texture *texture = GPU_offscreen_color_texture(offscreen);
      wm_draw_offscreen_texture_parameters(offscreen);

      for (int view = 0; view < 2; view++) {
        /* Draw view into offscreen buffer. */
        GPU_offscreen_bind(offscreen, false);
        wm_draw_window_onscreen(C, win, view);
        GPU_offscreen_unbind(offscreen, false);

        /* Draw offscreen buffer to screen. */
        GPU_texture_bind(texture, 0);

        wmWindowViewport(win);
        if (win->stereo3d_format->display_mode == S3D_DISPLAY_SIDEBYSIDE) {
          wm_stereo3d_draw_sidebyside(win, view);
        }
        else {
          wm_stereo3d_draw_topbottom(win, view);
        }

        GPU_texture_unbind(texture);
      }

      GPU_offscreen_free(offscreen);
    }
    else {
      /* Still draw something in case of allocation failure. */
      wm_draw_window_onscreen(C, win, 0);
    }
  }

  /* Only real presents capture/composite frost; offscreen screenshots call
   * wm_draw_window_onscreen directly and must not replace the live host cache. */
#if defined(_WIN32) || defined(__linux__)
  {
    Mixar_StallScope glass_scope("gpu", "window_glass");
    wm_draw_mixar_glass(CTX_wm_manager(C), win);
  }
#else
  wm_draw_mixar_glass(CTX_wm_manager(C), win);
#endif

#ifdef WITH_GHOST_CSD
  /* Rounded corners, run last so the corners are cut away no matter what covered them
   * (the title bar at the top, editor areas & the status bar at the bottom). */
  if (WM_window_is_csd(win)) {
    WM_window_csd_draw_corner_mask(win);
  }
#endif

  screen->do_draw = false;

  Mixar_StallScope end_frame_scope("gpu", "end_frame");
  GPU_context_end_frame(static_cast<GPUContext *>(win->runtime->gpuctx));
}

/**
 * Draw offscreen contexts not bound to a specific window.
 */
static void wm_draw_surface(bContext *C, wmSurface *surface)
{
  wm_window_clear_drawable(CTX_wm_manager(C));
  wm_surface_make_drawable(surface);

  GPU_context_begin_frame(surface->blender_gpu_context);

  surface->draw(C);

  GPU_context_end_frame(surface->blender_gpu_context);

  /* Avoid interference with window drawable. */
  wm_surface_clear_drawable();
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Window Screen Shot Utility (Front-Buffer & Off-Screen)
 *
 * Include here since it can involve low level buffer switching.
 * \{ */

static void wm_window_pixels_make_opaque(uint8_t *rect, const uint rect_len)
{
  for (size_t i = 0; i < rect_len; i++) {
    rect[4 * i + 3] = 0xff;
  }
}

uint8_t *WM_window_pixels_read_from_frontbuffer(const wmWindowManager *wm,
                                                const wmWindow *win,
                                                int r_size[2])
{
  /* Don't assert as file-save uses this for a screenshot, where redrawing isn't an option
   * because of the side-effects of drawing a window on save.
   * In this case the thumbnail might not work and there are currently no better alternatives. */
  // BLI_assert(WM_capabilities_flag() & WM_CAPABILITY_GPU_FRONT_BUFFER_READ);

  /* WARNING: Reading from the front-buffer immediately after drawing may fail,
   * for a slower but more reliable version of this function
   * #WM_window_pixels_read_from_offscreen should be preferred.
   * See it's comments for details on why it's needed, see also #98462. */
  bool setup_context = wm->runtime->windrawable != win;

  if (setup_context) {
    static_cast<GHOST_IWindow *>(win->runtime->ghostwin)->activateDrawingContext();
    GPU_context_active_set(static_cast<GPUContext *>(win->runtime->gpuctx));
  }

  const int2 win_size = WM_window_native_pixel_size(win);
  const uint rect_len = win_size[0] * win_size[1];
  uint8_t *rect = MEM_new_array_uninitialized<uint8_t>(4 * rect_len, __func__);

  GPU_frontbuffer_read_color(0, 0, win_size[0], win_size[1], 4, GPU_DATA_UBYTE, rect);

  if (setup_context) {
    if (wm->runtime->windrawable) {
      static_cast<GHOST_IWindow *>(wm->runtime->windrawable->runtime->ghostwin)
          ->activateDrawingContext();
      GPU_context_active_set(static_cast<GPUContext *>(wm->runtime->windrawable->runtime->gpuctx));
    }
  }

  /* Clear alpha, it is not set to a meaningful value in OpenGL. */
  wm_window_pixels_make_opaque(rect, rect_len);

  r_size[0] = win_size[0];
  r_size[1] = win_size[1];
  return rect;
}

void WM_window_pixels_read_sample_from_frontbuffer(const wmWindowManager *wm,
                                                   const wmWindow *win,
                                                   const int pos[2],
                                                   float r_col[3])
{
  BLI_assert(WM_capabilities_flag() & WM_CAPABILITY_GPU_FRONT_BUFFER_READ);
  bool setup_context = wm->runtime->windrawable != win;

  if (setup_context) {
    static_cast<GHOST_IWindow *>(win->runtime->ghostwin)->activateDrawingContext();
    GPU_context_active_set(static_cast<GPUContext *>(win->runtime->gpuctx));
  }

  /* NOTE(@jbakker): Vulkan backend isn't able to read 3 channels from a 4 channel texture with
   * data data-conversions is needed. Data conversion happens inline for all channels. This is a
   * vulkan backend issue and should be solved. However the solution has a lot of branches that
   * requires testing so a quick fix has been added to the place where this was used. The solution
   * is to implement all the cases in 'VKFramebuffer::read'.
   */
  float4 color_with_alpha;
  GPU_frontbuffer_read_color(pos[0], pos[1], 1, 1, 4, GPU_DATA_FLOAT, color_with_alpha);
  copy_v3_v3(r_col, color_with_alpha.xyz());

  if (setup_context) {
    if (wm->runtime->windrawable) {
      static_cast<GHOST_IWindow *>(wm->runtime->windrawable->runtime->ghostwin)
          ->activateDrawingContext();
      GPU_context_active_set(static_cast<GPUContext *>(wm->runtime->windrawable->runtime->gpuctx));
    }
  }
}

static bool wm_window_read_offscreen(bContext *C,
                                     wmWindow *win,
                                     const int2 &win_size,
                                     gpu::TextureFormat format,
                                     FunctionRef<void(GPUOffScreen *)> read_pixels)
{
#ifdef __APPLE__
  Mixar_StallScope scope("gpu", "window_read_offscreen");
  /* Sample region textures in their owning context without changing windrawable. */
  auto *window = static_cast<GHOST_IWindow *>(win->runtime->ghostwin);
  auto *target_gpu = static_cast<GPUContext *>(win->runtime->gpuctx);
  if (!window || !target_gpu) {
    return false;
  }
  GPUContext *previous_gpu = GPU_context_active_get();
  GHOST_IContext *previous_ghost = GHOST_IContext::getActiveDrawingContext();
  if (target_gpu != previous_gpu) {
    window->activateDrawingContext();
    GPU_context_active_set(target_gpu);
  }
  gpu::FrameBuffer *previous_fb = GPU_framebuffer_active_get();
  GPU_matrix_push();
  GPU_matrix_push_projection();
  BLI_SCOPED_DEFER([&] {
    GPU_matrix_pop_projection();
    GPU_matrix_pop();
    if (previous_fb && previous_fb != GPU_framebuffer_active_get()) {
      GPU_framebuffer_bind(previous_fb);
    }
    if (target_gpu != previous_gpu) {
      GPU_context_active_set(nullptr);
      if (previous_ghost) {
        previous_ghost->activateDrawingContext();
      }
      else {
        window->getDrawingContext()->releaseDrawingContext();
      }
      GPU_context_active_set(previous_gpu);
    }
  });

  /* Overlay callbacks must see the window under the eyedropper. */
  bContext *local = nullptr;
  if (CTX_wm_window(C) != win) {
    local = CTX_copy(C);
    CTX_wm_window_set(local, win);
    C = local;
  }
  BLI_SCOPED_DEFER([&] {
    if (local) {
      CTX_free(local);
    }
  });
#endif

  GPUOffScreen *offscreen = GPU_offscreen_create(
      win_size[0], win_size[1], false, format, GPU_TEXTURE_USAGE_SHADER_READ, false, nullptr);
  if (!offscreen) [[unlikely]] {
    return false;
  }
  GPU_offscreen_bind(offscreen, false);
  wm_draw_window_onscreen(C, win, -1);
  GPU_offscreen_unbind(offscreen, false);
  read_pixels(offscreen);
  GPU_offscreen_free(offscreen);
  return true;
}

uint8_t *WM_window_pixels_read_from_offscreen(bContext *C, wmWindow *win, int r_size[2])
{
  /* NOTE(@ideasman42): There is a problem reading the windows front-buffer after redrawing
   * the window in some cases (typically to clear UI elements such as menus or search popup).
   * With EGL `eglSurfaceAttrib(..)` may support setting the `EGL_SWAP_BEHAVIOR` attribute to
   * `EGL_BUFFER_PRESERVED` however not all implementations support this.
   * Requesting the ability with `EGL_SWAP_BEHAVIOR_PRESERVED_BIT` can even cause the EGL context
   * not to initialize at all.
   * Confusingly there are some cases where this *does* work, depending on the state of the window
   * and prior calls to swap-buffers, however ensuring the state exactly as needed to satisfy a
   * particular GPU back-end is fragile, see #98462.
   *
   * So provide an alternative to #WM_window_pixels_read that avoids using the front-buffer. */

  /* Draw into an off-screen buffer and read its contents. */
  const int2 win_size = WM_window_native_pixel_size(win);

  /* Determine desired offscreen format depending on HDR availability. */
  const gpu::TextureFormat format = get_hdr_framebuffer_format(WM_window_get_active_scene(win));
  const uint rect_len = win_size[0] * win_size[1];
  uint8_t *rect = nullptr;
  const auto read_pixels = [&](GPUOffScreen *offscreen) {
    rect = MEM_new_array_uninitialized<uint8_t>(4 * rect_len, __func__);
    GPU_offscreen_read_color(offscreen, GPU_DATA_UBYTE, rect);
  };
  if (!wm_window_read_offscreen(C, win, win_size, format, read_pixels)) {
    /* Asset preview crops validate the dimensions before using the buffer. */
    r_size[0] = r_size[1] = 0;
    return nullptr;
  }

#ifdef __APPLE__
  /* Keep island and pill alpha private to the native compositor. */
  wm_window_pixels_make_opaque(rect, rect_len);
#endif

  r_size[0] = win_size[0];
  r_size[1] = win_size[1];
  return rect;
}

/* MIXAR-2362 begin: the frame the context's region shows, without the regions over it. An
 * offscreen viewport render (`render.opengl`) leaves out an external render engine such as
 * Cycles, and the front-buffer cannot be read on every platform. The region is drawn again
 * first, so a draw callback can keep itself out of the frame. */
uint8_t *Mixar_region_pixels_read(bContext *C, int r_size[2])
{
  const wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = CTX_wm_window(C);
  ScrArea *area = CTX_wm_area(C);
  ARegion *region = CTX_wm_region(C);
  if (win == nullptr || area == nullptr || region == nullptr) {
    return nullptr;
  }
  const bool switched = Mixar_window_gpu_context_push(wm, win);
  wm_draw_region_test(C, area, region);
  GPUViewport *viewport = WM_draw_region_get_viewport(region);
  gpu::Texture *color = viewport ? GPU_viewport_color_texture(viewport, 0) : nullptr;
  GPUOffScreen *offscreen = nullptr;
  if (color) {
    r_size[0] = GPU_texture_width(color);
    r_size[1] = GPU_texture_height(color);
    offscreen = GPU_offscreen_create(r_size[0],
                                     r_size[1],
                                     false,
                                     gpu::TextureFormat::UNORM_8_8_8_8,
                                     GPU_TEXTURE_USAGE_SHADER_READ,
                                     false,
                                     nullptr);
  }
  uint8_t *rect = nullptr;
  if (offscreen) {
    rcti frame;
    BLI_rcti_init(&frame, 0, r_size[0] - 1, 0, r_size[1] - 1);
    rect = MEM_new_array_uninitialized<uint8_t>(4 * size_t(r_size[0]) * size_t(r_size[1]),
                                                __func__);
    GPU_offscreen_bind(offscreen, true);
    GPU_matrix_push_projection();
    GPU_matrix_push();
    wmViewport(&frame);
    GPU_viewport_draw_to_screen(viewport, 0, &frame);
    GPU_matrix_pop();
    GPU_matrix_pop_projection();
    GPU_offscreen_read_color(offscreen, GPU_DATA_UBYTE, rect);
    GPU_offscreen_unbind(offscreen, true);
    GPU_offscreen_free(offscreen);
  }
  if (switched) {
    Mixar_window_gpu_context_pop(wm);
  }
  return rect;
}
/* MIXAR-2362 end */

bool WM_window_pixels_read_sample_from_offscreen(bContext *C,
                                                 wmWindow *win,
                                                 const int pos[2],
                                                 float r_col[3])
{
  /* A version of #WM_window_pixels_read_from_offscreen that reads a single sample. */
  const int2 win_size = WM_window_native_pixel_size(win);
  zero_v3(r_col);

  /* While this shouldn't happen, return in the case it does. */
  BLI_assert(uint(pos[0]) < uint(win_size[0]) && uint(pos[1]) < uint(win_size[1]));
  if (!(uint(pos[0]) < uint(win_size[0]) && uint(pos[1]) < uint(win_size[1]))) {
    return false;
  }

#ifdef __APPLE__
  /* Keep the precision and extended range of Metal's window texture. */
  const gpu::TextureFormat format = gpu::TextureFormat::SFLOAT_16_16_16_16;
#else
  const gpu::TextureFormat format = gpu::TextureFormat::UNORM_8_8_8_8;
#endif
  return wm_window_read_offscreen(C, win, win_size, format, [&](GPUOffScreen *offscreen) {
    float rect_pixel[4];
    GPU_offscreen_read_color_region(offscreen, GPU_DATA_FLOAT, pos[0], pos[1], 1, 1, rect_pixel);
    copy_v3_v3(r_col, rect_pixel);
  });
}

/**
 * Return true when the front-buffer can be read reliably.
 */
static bool wm_window_pixels_read_use_frontbuffer()
{
#ifdef __APPLE__
  /* Activating a Metal context advances the swapchain even without a present. */
  return false;
#else
  if ((WM_capabilities_flag() & WM_CAPABILITY_GPU_FRONT_BUFFER_READ) == 0) {
    return false;
  }
  /* Not part of #WM_capabilities_flag as it depends on the GPU driver, not GHOST. */
  if (GPU_frontbuffer_read_workaround()) {
    return false;
  }
  return true;
#endif
}

uint8_t *WM_window_pixels_read(bContext *C, wmWindow *win, int r_size[2])
{
  if (wm_window_pixels_read_use_frontbuffer()) {
    return WM_window_pixels_read_from_frontbuffer(CTX_wm_manager(C), win, r_size);
  }
  return WM_window_pixels_read_from_offscreen(C, win, r_size);
}

bool WM_window_pixels_read_sample(bContext *C, wmWindow *win, const int pos[2], float r_col[3])
{
  if (wm_window_pixels_read_use_frontbuffer()) {
    WM_window_pixels_read_sample_from_frontbuffer(CTX_wm_manager(C), win, pos, r_col);
    return true;
  }
  return WM_window_pixels_read_sample_from_offscreen(C, win, pos, r_col);
}

bool WM_desktop_cursor_sample_read(float r_col[3])
{
  const GHOST_ISystem *ghost_system = GHOST_ISystem::getSystem();
  return ghost_system->getPixelAtCursor(r_col);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Main Update Call
 * \{ */

/* Quick test to prevent changing window drawable. */
static bool wm_draw_update_test_window(bContext *C, wmWindow *win)
{
#if defined(WIN32) || defined(__APPLE__)
  if (ED_agent_bubble_is_minimised_window(win)) {
    return false;
  }
#endif
  const wmWindowManager *wm = CTX_wm_manager(C);
  bScreen *screen = WM_window_get_active_screen(win);
  bool do_draw = false;

  for (ARegion &region : screen->regionbase) {
    if (region.runtime->do_draw_paintcursor) {
      screen->do_draw_paintcursor = true;
      region.runtime->do_draw_paintcursor = false;
    }
    if (region.runtime->visible && region.runtime->do_draw) {
      do_draw = true;
    }
  }

  ED_screen_areas_iter (win, screen, area) {
    for (ARegion &region : area->regionbase) {
      wm_draw_retag_after_draw_lock(region);
      const bool trace = (G.debug & G_DEBUG_EVENTS) && area->spacetype == SPACE_VIEW3D &&
                         region.regiontype == RGN_TYPE_WINDOW;
      const bool pending = trace && region.runtime->do_draw;
      wm_region_test_gizmo_do_draw(C, area, &region, true);
      const bool gizmo = trace && region.runtime->do_draw;
      wm_region_test_render_do_draw(C, win, area, &region);
      if (trace && region.runtime->do_draw) {
        printf("Mixar View3D redraw source=%s flags=%x\n",
               pending ? "pending" : (gizmo ? "gizmo" : "render"),
               uint(region.runtime->do_draw));
      }
#ifdef WITH_XR_OPENXR
      wm_region_test_xr_do_draw(wm, area, &region);
#endif

      if (region.runtime->visible && region.runtime->do_draw) {
        do_draw = true;
      }
    }
  }

  if (do_draw) {
    return true;
  }

  if ((G.debug & G_DEBUG_EVENTS) && Mixar_window_has_agent_bubble(win) &&
      (screen->do_refresh || screen->do_draw || screen->do_draw_paintcursor))
  {
    printf("Mixar island composite screen=%d refresh=%d cursor=%d\n",
           int(screen->do_draw), int(screen->do_refresh), int(screen->do_draw_paintcursor));
  }
  if (screen->do_refresh) {
    return true;
  }
  if (screen->do_draw) {
    return true;
  }
  if (screen->do_draw_gesture) {
    return true;
  }
  if (screen->do_draw_paintcursor) {
    return true;
  }
  if (screen->do_draw_drag) {
    return true;
  }

  if (wm_software_cursor_needed()) {
    GrabState grab_state;
    if (wm_software_cursor_needed_for_window(win, &grab_state)) {
      if (wm_software_cursor_motion_test(win)) {
        return true;
      }
    }
    else {
      /* Detect the edge case when the previous draw used the software cursor but this one doesn't,
       * it's important to redraw otherwise the software cursor will remain displayed. */
      if (g_software_cursor.winid == win->winid) {
        return true;
      }
    }
  }

#ifndef WITH_XR_OPENXR
  UNUSED_VARS(wm);
#endif

  return false;
}

/* Clear drawing flags, after drawing is complete so any draw flags set during
 * drawing don't cause any additional redraws. */
static void wm_draw_update_clear_window(bContext *C, wmWindow *win)
{
  bScreen *screen = WM_window_get_active_screen(win);

  ED_screen_areas_iter (win, screen, area) {
    for (ARegion &region : area->regionbase) {
      wm_region_test_gizmo_do_draw(C, area, &region, false);
    }
  }

  screen->do_draw_gesture = false;
  screen->do_draw_paintcursor = false;
  screen->do_draw_drag = false;
}

void WM_paint_cursor_tag_redraw(wmWindow *win, ARegion * /*region*/)
{
  if (win) {
    bScreen *screen = WM_window_get_active_screen(win);
    screen->do_draw_paintcursor = true;
  }
}

bool Mixar_window_draw_skipped(const wmWindow *win)
{
#ifdef WIN32
  /* The QA/UI-control dump asks too, outside the draw loop (no GHOST window
   * in background mode). */
  const GHOST_IWindow *ghost_window = static_cast<GHOST_IWindow *>(win->runtime->ghostwin);
  if (ghost_window && ghost_window->getState() == GHOST_kWindowStateMinimized) {
    /* Do not update minimized windows, gives issues on Intel (see #33223)
     * and AMD (see #50856). it seems logical to skip update for invisible window anyway. */
    return true;
  }
#endif

#if defined(WIN32) || defined(__APPLE__)
  /* Mixar: never draw or present a window that is natively hidden.
   *
   * The Agent Bubble overlay windows are hidden with ShowWindow(SW_HIDE) /
   * orderOut: while the bubble is minimised to its pill or suppressed for a
   * modal — they stay in `wm->windows` so upstream's loop keeps drawing
   * them and calling SwapBuffers on their GL contexts. Upstream Blender
   * never hides a GHOST window, so this present-into-a-hidden-window state
   * is Mixar-only, and NVIDIA's GL driver intermittently crashes on it
   * right after resume-from-sleep (access violation in DrvPresentBuffers,
   * nvoglv64.dll). The minimized-state skip above doesn't catch it:
   * SW_HIDE windows still report GHOST_kWindowStateNormal.
   *
   * The bubble restore paths force a refresh + redraw tag after re-showing
   * the window, so skipping updates while hidden never leaves stale
   * content on screen. */
  /* The island releases its RNA UI before its native fade/hide. Keep the
   * last framebuffer for that animation instead of rebuilding freed blocks. */
  if (ED_agent_bubble_is_minimised_window(win) ||
      (win->runtime->ghostwin != nullptr && !Mixar_WindowIsVisible(win->runtime->ghostwin)))
  {
    return true;
  }
#endif
  UNUSED_VARS(win);
  return false;
}

#ifdef WITH_OPENGL_BACKEND
static void wm_gl_drain_buffers(wmWindowManager *wm)
{
  if (GPU_backend_get_type() != GPU_BACKEND_OPENGL || !GPU_mixar_gl_buffers_pending()) {
    return;
  }
  Mixar_StallScope scope("gpu", "buffer_orphans");
  GPU_mixar_gl_buffers_drain();
  wmWindow *saved = wm->runtime->windrawable;
  if (!GPU_mixar_gl_buffers_pending() ||
      GPU_context_active_get() != (saved ? saved->runtime->gpuctx : nullptr) ||
      GPU_framebuffer_active_get() != GPU_framebuffer_back_get())
  {
    return;
  }

  /* Hidden windows may never redraw. Visit only owners with work before the
   * next scene allocates buffers. No swap, draw or scene evaluation. */
  for (wmWindow &win : wm->windows) {
    GPUContext *ctx = static_cast<GPUContext *>(win.runtime->gpuctx);
    if (&win != saved && ctx && win.runtime->ghostwin && GPU_mixar_gl_buffers_pending(ctx)) {
      /* Buffer maintenance needs only the context, even without a previous drawable. */
      wm_window_make_drawable(wm, &win, false);
    }
  }
  if (saved != wm->runtime->windrawable) {
    if (saved) {
      wm_window_make_drawable(wm, saved);
    }
    else {
      wm_window_clear_drawable(wm);
    }
  }
  if (GPU_mixar_gl_buffers_pending()) {
    DRW_mixar_gl_drain_idle(GPU_mixar_gl_buffers_pending);
  }
}
#endif

void wm_draw_update(bContext *C)
{
  PRF_scope(ProfileCategory::Draw);

  wmWindowManager *wm = CTX_wm_manager(C);
  const bool rna_disallow_writes = true;

  CTX_rna_disallow_write_set_p(C, &rna_disallow_writes);

  GPU_context_main_lock();

  GPU_render_begin();
#ifdef WITH_OPENGL_BACKEND
  wm_gl_drain_buffers(wm);
#endif
  {
    Mixar_StallScope stall_scope("gpu", "GPU_render_step");
    GPU_render_step();
  }

  wm_draw_mixar_glass_update(wm);

#ifdef WITH_METAL_BACKEND
  /* Reset drawable to ensure GPU context activation happens at least once per frame if only a
   * single context exists. This is required to ensure the default framebuffer is updated
   * to be the latest backbuffer. */
  wm_window_clear_drawable(wm);
#endif

  for (wmWindow &win : wm->windows) {
    CTX_wm_window_set(C, &win);

    /* Query native visibility only for a pending draw, before binding or presenting. */
    if (wm_draw_update_test_window(C, &win) && !Mixar_window_draw_skipped(&win)) {
      PRF_frame_mark_start("Window Drawing"_ustr);
      char stall_name[96];
      /* Sets context window+screen. */
      {
        SNPRINTF_UTF8(
            stall_name, "acquire_window/%s", WM_window_get_active_screen(&win)->id.name + 2);
        Mixar_StallScope scope("gpu", stall_name);
        wm_window_make_drawable(wm, &win);
        wm_window_swap_buffer_acquire(&win);
      }

      /* Notifiers for screen redraw. */
      ED_screen_ensure_updated(C, wm, &win);

      wm_draw_window(C, &win);
      wm_draw_update_clear_window(C, &win);

      {
        SNPRINTF_UTF8(
            stall_name, "present_window/%s", WM_window_get_active_screen(&win)->id.name + 2);
        Mixar_StallScope scope("gpu", stall_name);
        wm_window_swap_buffer_release(&win);
      }
      PRF_frame_mark_end("Window Drawing"_ustr);
    }
  }

  CTX_wm_window_set(C, nullptr);

  /* Draw surfaces (non-windows, currently only used for XR). */
  wm_surfaces_iter(C, wm_draw_surface);

  /* Restore GPU context to the last valid window if surface drawing cleared it, also restore DPI.
   * This is required for GPU rendering code called before the next window redraw. Such as by
   * events, handlers and notifiers (see #WM_main). */
  if (wm->runtime->windrawable == nullptr && GPU_context_active_get() == nullptr) {
    for (wmWindow &win : wm->windows.items_reversed()) {
      if (win.runtime->ghostwin) {
        wm_window_make_drawable(wm, &win);
        break;
      }
    }
  }

  GPU_render_end();
  GPU_context_main_unlock();

  CTX_rna_disallow_write_set_p(C, nullptr);
}

void wm_draw_region_clear(wmWindow *win, ARegion * /*region*/)
{
  bScreen *screen = WM_window_get_active_screen(win);
  if ((G.debug & G_DEBUG_EVENTS) && Mixar_window_has_agent_bubble(win)) {
    printf("Mixar island screen source=region_clear\n");
  }
  screen->do_draw = true;
}

void WM_draw_region_free(ARegion *region)
{
  wm_draw_region_buffer_free(region);
}

void wm_draw_region_test(bContext *C, ScrArea *area, ARegion *region)
{
  /* Function for redraw timer benchmark. */
  bool use_viewport = WM_region_use_viewport(area, region);
  wmWindow *win = CTX_wm_window(C);
  Scene *scene = WM_window_get_active_scene(win);
  wm_draw_region_buffer_create(scene, region, false, use_viewport);
  /* MIXAR-2231: skip a region whose viewport textures failed to allocate. */
  if (wm_draw_region_bind(region, 0)) {
    ED_region_do_draw(C, region);
    wm_draw_region_unbind(region);
  }
  region->runtime->do_draw = 0;
}

void WM_redraw_windows(bContext *C)
{
  wmWindow *win_prev = CTX_wm_window(C);
  ScrArea *area_prev = CTX_wm_area(C);
  ARegion *region_prev = CTX_wm_region(C);

  wm_draw_update(C);

  CTX_wm_window_set(C, win_prev);
  CTX_wm_area_set(C, area_prev);
  CTX_wm_region_set(C, region_prev);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Region Viewport Drawing
 *
 * This is needed for viewport drawing for operator use
 * (where the viewport may not have drawn yet).
 *
 * Otherwise avoid using these since they're exposing low level logic externally.
 *
 * \{ */

void WM_draw_region_viewport_ensure(Scene *scene, ARegion *region, short space_type)
{
  bool use_viewport = wm_region_use_viewport_by_type(space_type, region->regiontype);
  wm_draw_region_buffer_create(scene, region, false, use_viewport);
}

void WM_draw_region_viewport_bind(ARegion *region)
{
  wm_draw_region_bind(region, 0);
}

void WM_draw_region_viewport_unbind(ARegion *region)
{
  wm_draw_region_unbind(region);
}

/** \} */

}  // namespace blender

/* -------------------------------------------------------------------- */
/** \name Mixar: live window client bounds
 *
 * `wmWindow::posx/posy` are refreshed only from GHOST move/size events, so a
 * window the OS re-seated at creation (dock, menu bar) or one Mixar moves
 * natively (the Agent island's pill glide) reports a stale position. The
 * onboarding tour needs the island's TRUE footprint in the main window's
 * pixels to draw around it, so this asks GHOST directly.
 * \{ */

namespace blender {

bool Mixar_window_live_client_rect(const wmWindow *win, int r_rect[4])
{
  if (win == nullptr || win->runtime == nullptr || win->runtime->ghostwin == nullptr) {
    return false;
  }
  const GHOST_IWindow *ghost_window = static_cast<const GHOST_IWindow *>(
      win->runtime->ghostwin);
  GHOST_Rect rect;
  ghost_window->getClientBounds(rect);
  r_rect[0] = rect.l_;
  r_rect[1] = rect.t_;
  r_rect[2] = rect.r_;
  r_rect[3] = rect.b_;
  return true;
}

#if defined(__APPLE__) || defined(_WIN32)
extern "C" bool Mixar_WindowGetContentRectInParent(void *child_handle,
                                                   void *parent_handle,
                                                   int *r_x,
                                                   int *r_y,
                                                   int *r_w,
                                                   int *r_h);
#endif

/* `win`'s client rect in `host`'s client coordinates (points, bottom-left
 * origin): (x, y, w, h). Exact across window styles because it compares
 * native content rects, unlike GHOST client bounds (see above). */
bool Mixar_window_content_rect_in(const wmWindow *win, const wmWindow *host, int r_rect[4])
{
#if defined(__APPLE__) || defined(_WIN32)
  if (win == nullptr || host == nullptr || win->runtime == nullptr || host->runtime == nullptr ||
      win->runtime->ghostwin == nullptr || host->runtime->ghostwin == nullptr)
  {
    return false;
  }
  return Mixar_WindowGetContentRectInParent(
      win->runtime->ghostwin, host->runtime->ghostwin, &r_rect[0], &r_rect[1], &r_rect[2], &r_rect[3]);
#else
  UNUSED_VARS(win, host, r_rect);
  return false;
#endif
}

}  // namespace blender

/** \} */
