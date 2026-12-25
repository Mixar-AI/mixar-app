/* SPDX-FileCopyrightText: 2026 Mixar Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spagentbubble
 *
 * Agent Bubble — small chat overlay editor for Mixar.
 *
 * Three regions stacked vertically: header (status pill), main
 * (scrollable history), footer (input + send). Modeled on
 * space_mixie_chat / space_texture_sets but trimmed to just what we
 * need for the floating agent bubble use case. Intended to be opened
 * in a small tear-off Blender window so it floats over the user's
 * working area while still being a real editor (native scroll, native
 * input, drag-resize, etc.).
 */

#include <climits>
#include <cstdint>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"
#include "BLI_string_utf8.hh"
#include "BLI_utildefines.hh"

#include "BLT_translation.hh"

#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_report.hh"
#include "BKE_screen.hh"

#include "ED_screen.hh"
#include "ED_space_api.hh"
#include "ED_moodboard_attachment.hh"

#include "WM_api.hh"
#include "wm_draw_mixar_glass.hh"
#include "WM_keymap.hh"
#include "WM_types.hh"

#include "BLI_rect.hh"

#include "agent_ui_model_card.hh"
#include "agent_ui_engine.hh"
#include "agent_ui_provider.hh"

#include "UI_interface.hh"
#include "UI_resources.hh"

#include "BLO_read_write.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"

#include "DNA_scene_types.h"
#include "DNA_space_types.h"
#include "DNA_userdef_types.h"

#include "GPU_framebuffer.hh"
#include "GPU_immediate.hh"
#include "GPU_immediate_util.hh"
#include "GPU_matrix.hh"
#include "UI_view2d.hh"
#include "BLI_string.hh"
#include "BLI_time.hh"

#include "BLF_api.hh"

#include "GPU_state.hh"

#include "UI_interface_c.hh"
#include "UI_interface_layout.hh"

#include "ED_mixar_glass.hh"
#include "ED_mixie_chat_asset_picker.hh"

#include "agent_bubble_glass.hh"
#include "wm_bubble_open.hh"
#include "agent_bubble_intern.hh"
#include "agent_bubble_references.hh"
#include "agent_bubble_size.hh"
#include "agent_ui_asset_picker.hh"
#include "agent_ui_draw.hh"
#include "agent_ui_generations.hh"
#include "agent_ui_layout.hh"
#include "agent_ui_motion.hh"
#include "agent_ui_cat_scheduler.hh"
#include "agent_ui_christmas.hh"
#include "agent_ui_pill_cat.hh"
#include "agent_ui_pill_draft.hh"
#include "agent_ui_queue.hh"
#include "agent_ui_tab3d.hh"
#include "agent_ui_tabsplat.hh"
#include "agent_ui_tabmedia.hh"
#include "agent_ui_theme.hh"

/* Mixar 5.2 port: namespace wrap. */
namespace blender {

/* Slim region sizing + bubble window dimensions.
 *
 * Defined up here (rather than next to the operator that consumes
 * them) because agent_bubble_create() — which runs much earlier in
 * the file — needs the footer/header constants too. Moving the
 * defines closer to the usage at the top of the file resolves the
 * "use of undeclared identifier" error the build hit when these
 * lived inside the operator section.
 *
 * Header / footer prefsizey values match what space_agent_bubble's
 * region setup requests; the drag op (bubble_header_drag_op.py)
 * mirrors them in Python so its min-height clamp stays in sync. */
#define AGENT_BUBBLE_HEADER_HEIGHT 18
/* Footer needs room for the multi-line input wrapper (1 line default,
 * up to 4 lines when typing) plus the Mode + Send action row. 90 px
 * fits a 1-line composer + the action row comfortably; the wrapper's
 * internal scroll handles overflow when the input grows. */
#define AGENT_BUBBLE_FOOTER_HEIGHT 90
/* Island chrome slabs, logical px at the default 560-wide window (island
 * units x 560/1310). Re-synced to the live width each frame by the composer
 * region's layout callback. */
#define AGENT_BUBBLE_TOP_CHROME_HEIGHT 64
#define AGENT_BUBBLE_BOTTOM_CHROME_HEIGHT 63
/* Open defaults are 10% larger than the previous 616x209 / 616x370 cut.
 * Logical OS units keep the same physical footprint across backing scales. */
#define AGENT_BUBBLE_DEFAULT_WIDTH 678
/* Empty-state height: chrome plus a short whole-panel prompt. Shorter than
 * the artboard so the island does not cover the viewport before a
 * conversation exists. Manual resizing retains the earlier, smaller floor. */
#define AGENT_BUBBLE_DEFAULT_HEIGHT 230
/* Matches the empty-state window. Region sizey is unscaled: Blender
 * multiplies it by UI_SCALE_FAC, so an already-scaled AGENT_DU(...) value
 * would double-scale and the region would come back twice the window. */
#define AGENT_BUBBLE_ISLAND_HEIGHT_PX 230
/* The island's three slabs, unscaled. Top = pill + tab strip + card header,
 * bottom = input line + chip row; the transcript takes what is left. */
/* Slab heights are artboard UNITS; the layout converts them with the same
 * window-derived ratio the island uses, because region->sizey is unscaled
 * while the island is laid out in winrct (physical) space. Hard-coding them in
 * unscaled pixels made every slab half the height its content needed. */
#define AGENT_BUBBLE_SLAB_TOP_UNITS 149
#define AGENT_BUBBLE_SLAB_BOTTOM_UNITS 133
#define AGENT_BUBBLE_SLAB_TOP_PX 64
#define AGENT_BUBBLE_SLAB_BOTTOM_PX 57
/* Blender enforces a minimum height on the main (WINDOW) region. If the two
 * slabs claim the whole window it does not shrink to zero — it OVERLAPS them,
 * and the overlap both repaints the slab's pixels every frame (the blink) and
 * covers the top of the input field (the missing text). So the empty-state
 * slab takes everything EXCEPT that reserve. */
#define AGENT_BUBBLE_WINDOW_MIN_PX 52
/* Extra height applied once a conversation exists, so the transcript has
 * room without a permanently tall slab over the viewport. */
#define AGENT_BUBBLE_TRANSCRIPT_HEIGHT 177
#define AGENT_BUBBLE_MIN_WIDTH 560
#define AGENT_BUBBLE_MIN_HEIGHT 190
#define AGENT_BUBBLE_ATTACHMENT_HEIGHT_DELTA 80
#define AGENT_BUBBLE_EXPANDED_HEIGHT 432
#define AGENT_BUBBLE_BODY_MIN_HEIGHT 120
#define AGENT_BUBBLE_AUTOGROW_SLACK 12
#ifdef _WIN32
#  define AGENT_BUBBLE_ATTACHMENT_AUTOGROW_EXTRA 72
#else
#  define AGENT_BUBBLE_ATTACHMENT_AUTOGROW_EXTRA 48
#endif
#define AGENT_BUBBLE_AUTOGROW_TOP_RESERVE 46

/* Window radius tracks the card (~14 px at the 0.7 compact width) so the
 * island's rounded corners are not clipped square by a tighter frame. */
#define AGENT_BUBBLE_CORNER_RADIUS 14.0f

#ifdef __linux__
extern "C" void Mixar_WindowSetCustomDecoration(void *window_handle, int width, int height, float radius);
extern "C" bool Mixar_WindowBeginNativeDrag(void *window_handle);
extern "C" bool Mixar_WindowUpdateNativeDrag(void *window_handle);
extern "C" bool Mixar_WindowEndNativeDrag(void *window_handle);
extern "C" bool Mixar_WindowSetNativeSize(void *window_handle, int width, int height);
extern "C" bool Mixar_WindowBeginNativeResize(void *window_handle, int edges);
extern "C" bool Mixar_WindowGetContentSize(void *window_handle, int *width, int *height);
extern "C" void Mixar_WindowGetContentPixelSize(void *window_handle, int *width, int *height);
extern "C" void Mixar_WindowForceSize(void *window_handle, int width, int height);
extern "C" void Mixar_WindowSetMinContentSize(void *window_handle, int width, int height);
extern "C" void Mixar_WindowMakeKey(void *window_handle);
#endif

/* Mixar overlay functions — see GHOST_SystemCocoa.mm (macOS) and
 * GHOST_SystemWin32.cc (Windows). Declared here as extern "C" so we
 * don't need a fresh GHOST header just for these (the editor build
 * doesn't include the GHOST internals normally). On Linux the symbols
 * won't exist; guard the call sites with the platform macro. */
#if defined(__APPLE__) || defined(_WIN32)
extern "C" void Mixar_WindowSetChromeless(void *window_handle, bool chromeless);
extern "C" bool Mixar_WindowContainsScreenCursor(void *window_handle, int margin_pt);
extern "C" void Mixar_WindowFloatIn(void *window_handle, int rise_pt, float duration);
extern "C" void Mixar_WindowFloatOut(void *window_handle, int sink_pt, float duration);
extern "C" void Mixar_WindowForceSize(void *window_handle, int width, int height);
extern "C" void Mixar_WindowSetCornerRadius(void *window_handle, float radius);
extern "C" void Mixar_WindowSetCapsuleOrnament(void *window_handle,
                                              float radius,
                                              float top_inset,
                                              float left_inset,
                                              float right_inset,
                                              const float *xy,
                                              const int *counts,
                                              int polygon_count);
extern "C" void Mixar_WindowSetMinContentSize(void *window_handle,
                                              int width,
                                              int height);
#ifdef __APPLE__
extern "C" void Mixar_WindowSetMaxContentSize(void *window_handle,
                                              int width,
                                              int height);
#endif
extern "C" void Mixar_WindowBeginDrag(void *window_handle);
#ifdef _WIN32
extern "C" void Mixar_WindowUpdateDrag(void *window_handle);
extern "C" void Mixar_WindowEndDrag(void *window_handle);
extern "C" void Mixar_WindowSetParentTracked(void *child_handle, void *parent_handle);
#endif
extern "C" void Mixar_WindowSetParent(void *child_handle, void *parent_handle);
extern "C" void Mixar_WindowPositionAboveParent(void *child_handle,
                                                void *parent_handle,
                                                int offset_x,
                                                int offset_y);
extern "C" bool Mixar_WindowHasChildWindow(void *parent_handle);
extern "C" void Mixar_WindowSetBorderless(void *window_handle);
extern "C" void Mixar_WindowSetFloatingLevel(void *window_handle);
extern "C" void Mixar_WindowSetHidesOnDeactivate(void *window_handle, bool hides);
extern "C" void Mixar_WindowBindToParentSpace(void *window_handle);
extern "C" void Mixar_WindowOrderOut(void *window_handle);
extern "C" void Mixar_WindowOrderFront(void *window_handle);
extern "C" void Mixar_WindowDetachFromParent(void *child_handle, void *parent_handle);
extern "C" void Mixar_WindowSnapToCentreBottom(void *window_handle, int margin_bottom);
extern "C" void Mixar_WindowSetParentPlain(void *child_handle, void *parent_handle);
extern "C" void Mixar_WindowSnapToCentreBottomOfWindow(void *child_handle,
                                                       void *parent_handle,
                                                       int margin_bottom);
extern "C" void Mixar_WindowAnchorAtParentCentreBottom(void *child_handle,
                                                       void *parent_handle,
                                                       int margin_bottom);
extern "C" void Mixar_WindowAnchorAtParentOffset(void *child_handle,
                                                 void *parent_handle,
                                                 int offset_x,
                                                 int offset_y);
extern "C" bool Mixar_WindowGetParentOffset(void *child_handle,
                                            void *parent_handle,
                                            int *r_offset_x,
                                            int *r_offset_y);
extern "C" bool Mixar_WindowGetContentSize(void *window_handle, int *r_width, int *r_height);
extern "C" void Mixar_WindowPlaceInParent(void *child_handle,
                                          void *parent_handle,
                                          int offset_x,
                                          int offset_y);
extern "C" void Mixar_WindowAnimateFrameToCentreBottomOfWindow(
    void *child_handle, void *parent_handle,
    int new_width, int new_height, int margin_bottom, float duration);
extern "C" void Mixar_WindowAnimateAlphaTo(
    void *window_handle, float target_alpha, float duration);
extern "C" void Mixar_WindowSetAlpha(void *window_handle, float alpha);
extern "C" void Mixar_WindowMakeKey(void *window_handle);
extern "C" void Mixar_AppActivate(void *window_handle);
extern "C" void Mixar_WindowMarkAsFloatingDock(void *window_handle);
extern "C" void Mixar_DispatchMainAfter(float delay_seconds,
                                        void (*callback)(void *),
                                        void *user_data);
extern "C" void Mixar_WindowGetContentPixelSize(
    void *window_handle, int *r_width, int *r_height);
extern "C" int Mixar_WindowGetMaxHeightToScreenTop(
    void *window_handle, int reserve_top);

#endif

void agent_bubble_replace_frost_wash(const rctf *rect, const float rgba[4])
{
  const GPUBlend blend_prev = GPU_blend_get();
  GPU_color_mask(true, true, true, true);
  GPU_blend(GPU_BLEND_NONE);
  GPUVertFormat *format = immVertexFormat();
  const uint pos = GPU_vertformat_attr_add(
      format, "pos", blender::gpu::VertAttrType::SFLOAT_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
  const float premul[4] = {rgba[0] * rgba[3], rgba[1] * rgba[3], rgba[2] * rgba[3], rgba[3]};
  immUniformColor4fv(premul);
  immRectf(pos, rect->xmin, rect->ymin, rect->xmax, rect->ymax);
  immUnbindProgram();
  GPU_blend(blend_prev);
}

/* Framebuffer clears and replacement fills need the same premultiplied bed as
 * the pill. Zero alpha with nonzero RGB brightens the transcript on Metal. */
static void agent_bubble_island_panel_color(float r_rgba[4])
{
  if (agent_bubble_island_bed_is_transparent()) {
    float wash[4] = AGENT_COL_GLASS_WASH;
#if defined(WIN32) || defined(__linux__)
    agent_bubble_composited_island_wash(wash);
#endif
    r_rgba[0] = wash[0] * wash[3];
    r_rgba[1] = wash[1] * wash[3];
    r_rgba[2] = wash[2] * wash[3];
    r_rgba[3] = wash[3];
    return;
  }
  MIXAR_THEME_LOAD(surface, Canvas);
  r_rgba[0] = surface[0];
  r_rgba[1] = surface[1];
  r_rgba[2] = surface[2];
#ifdef WIN32
  /* Opaque fallback, including Windows High Contrast. Canvas alpha would expose the host. */
  r_rgba[3] = 1.0f;
#else
  r_rgba[3] = surface[3];
#endif
}

/* Agent transcript callbacks live in bf_editor_space_mixie_chat with the
 * shared renderer, input and connection contracts. The island owns its own
 * composer and chrome; there is no standalone chat editor. */
struct ScrArea;
struct wmWindow;
struct wmRegionListenerParams;
struct SpaceMixieChat;

void mixie_chat_operatortypes();
void mixie_chat_keymap(wmKeyConfig *keyconf);
void mixie_chat_dropboxes();
void mixie_chat_qa_targets_register();

void mixie_chat_main_region_init(wmWindowManager *wm, ARegion *region);
/* Message + overlay painters, called directly by the transcript region so it
 * can paint the island's card underneath them (mixie_chat_main_region_draw
 * clears the background first, which would wipe the card out). */
void mixie_chat_draw_messages(const bContext *C, ARegion *region);
int mixie_chat_ui_handler(bContext *C, const wmEvent *event, void *userdata);
void mixie_chat_ui_handler_remove(bContext *C, void *userdata);
void mixie_chat_set_view_band(SpaceMixieChat *smixie, const rcti *band);
void mixie_chat_reapply_view_band(SpaceMixieChat *smixie, ARegion *region);
void mixie_chat_draw_history_overlay(const bContext *C, ARegion *region);
/* Scribble ink canvas painter (mixie_chat_ink_overlay.cc). Drawn directly by
 * the transcript region in the EMPTY state, where the whole-panel field would
 * otherwise cover the canvas the user is writing on. */
bool mixie_chat_ink_read_visible(wmWindowManager *wm);
bool mixie_chat_rules_read_visible(wmWindowManager *wm);
bool mixie_chat_history_read_visible(wmWindowManager *wm);
void mixie_chat_draw_rules_overlay(const bContext *C, ARegion *region);
void mixie_chat_draw_ink_overlay(const bContext *C, ARegion *region);
void mixie_chat_draw_ink_strokes_for_region(const bContext *C, ARegion *region);
void mixie_chat_ink_draw_canvas(
    const rctf *rect, float scale, float origin_x, float origin_y, float ease);
ARegion *mixie_chat_ink_area_main_region(ScrArea *area);
void mixie_chat_ink_footer_handler_register(ARegion *region);
void mixie_chat_ink_header_handler_register(ARegion *region);
void mixie_chat_main_region_layout(const bContext *C, ARegion *region);
void mixie_chat_main_region_draw(const bContext *C, ARegion *region);
void mixie_chat_main_region_exit(wmWindowManager *wm, ARegion *region);
void mixie_chat_main_region_listener(const wmRegionListenerParams *params);
void mixie_chat_main_region_cursor(wmWindow *win, ScrArea *area, ARegion *region);

/* Free per-space runtime cache (layout, hover, scroll). Called from
 * agent_bubble_free — safe because SpaceAgentBubble is layout-
 * compatible with SpaceMixieChat (see DNA_space_types.h). */
void mixie_chat_free_runtime(struct SpaceMixieChat *smixie);
void mixie_chat_clear_property_caches();
void footer_cache_clear();

/* Drops the cached per-message rects. The transcript rebuilds them on its
 * next draw (an empty cache is itself a rebuild trigger), so this is only
 * ever a cost, never a loss. */
void mixie_chat_clear_layout_cache(struct SpaceMixieChat *smixie);

/* interface_mixar_drag_query.cc — ui::Button is private to the interface module,
 * so the "is this press already owned by a button waiting to drag?" question
 * has to be asked over there. Declared here rather than included: the header
 * lives inside editors/interface. */
bool UI_mixar_region_active_but_is_draggable(ARegion *region);

/* Static state used by the minimise / restore / expand-toggle ops.
 *
 * We need persistent pointers to the bubble + pill ghost windows
 * so the ops (which can be invoked from either window's header
 * context) can address the right pair. Set when the bubble is
 * opened; cleared lazily on subsequent opens.
 *
 * `g_bubble_minimised` reflects the AppKit hide/show state for
 * convenience — Python and the ops both consult it to skip
 * redundant work (e.g. clicking the pill while not minimised is a
 * no-op). */
static void *g_bubble_ghostwin = nullptr;
static void *g_pill_ghostwin = nullptr;
/* One-shot: has this bubble already been grown to make room for a
 * conversation? Reset when the bubble window closes. */
#if defined(__APPLE__) || defined(_WIN32) || defined(__linux__)
static void agent_bubble_request_resize(const bContext *C, int target_height, int height_floor);
#endif
static bool g_bubble_grown_for_chat = false;
static bool g_bubble_minimised = false;
/* Delayed AppKit completions may outlive a restore or a newer collapse. */
static uintptr_t g_bubble_motion_generation = 0;
static bool g_bubble_minimise_pending = false;
static bool g_bubble_expanded = false;
#ifdef __linux__
/* Wayland resize/configure delivery is asynchronous. Coalesce rapid mode
 * changes and keep the last requested geometry until it settles. */
static int g_linux_transition_width = 0, g_linux_transition_height = 0;
static int g_linux_transition_stable_ticks = 0;
static void linux_bubble_sync_transition(bContext *C);
static void linux_bubble_track_geometry(int width, int height)
{
  g_linux_transition_width = (WM_capabilities_flag() & WM_CAPABILITY_WINDOW_POSITION) ? 0 : width;
  g_linux_transition_height = height;
  g_linux_transition_stable_ticks = 0;
}

#endif

static bool g_bubble_had_pending_attachments = false;
static int g_bubble_last_min_height = 0;

/* The host (main Mixar) window that the agent bubble was opened
 * from. Stashed when the open op runs so the minimise / restore
 * paths can re-parent the pill onto Mixar's main window — that's
 * what makes the pill follow the user's drags instead of staying
 * pinned to a screen coordinate. nullptr until the first open. */
static void *g_host_ghostwin = nullptr;

/* Where the user last put the minimised pill: an offset from the host
 * window's top-left in logical points (y-down, the convention the
 * Mixar_Window*ParentOffset helpers share on both platforms), valid once
 * the user has dragged the pill (`g_pill_user_placed`). Every path that
 * seats the pill for the minimised state reads these through
 * pill_seat_on_host(); until the first drag the seat is the design's
 * centre-bottom. Deliberately NOT cleared with the window pointers on
 * close/free: a file load recreates the island's windows around the same
 * host, and the seat the user chose is still where they expect it. */
static bool g_pill_user_placed = false;
static int g_pill_user_offset_x = 0;
static int g_pill_user_offset_y = 0;
/* Expanded geometry in host-relative logical points. Both forms share the
 * bottom-center seat; moving the host between collapse and restore is safe. */
static bool g_bubble_seat_valid = false;
static int g_bubble_seat_x = 0, g_bubble_seat_y = 0;
static int g_bubble_seat_width = 0, g_bubble_seat_height = 0;


/* Handwriting PAD. While the handwriting canvas is open the island is re-seated as a tall,
 * narrow writing pad on the host window's right third, so the 3D viewport
 * stays clear for sketching; the frame it had before is restored on disarm.
 * Driven by the hover tick's edge on `mixie_chat_ink_read_visible` — the
 * ONE place that already polls the mode from C++, so every arm/disarm path
 * (chip, header toggle, Esc, send, the freeze modal dying) is covered
 * without Python plumbing. The saved frame is an offset from the host's
 * top-left plus a logical size, so a host that moved meanwhile still gets
 * the island back where it was relative to it. */
static bool g_bubble_pad_active = false;
static bool g_pad_saved_valid = false;
static int g_pad_saved_w = 0;
static int g_pad_saved_h = 0;
static int g_pad_saved_off_x = 0;
static int g_pad_saved_off_y = 0;

/* Custom background colour for the agent bubble.  Set via the
 * mixar.bubble_set_bg_color operator.  The override is pushed into
 * the shared mixie_chat draw functions via
 * mixie_chat_set_bg_override / mixie_chat_clear_bg_override —
 * see mixie_chat_main_region.cc. */
static bool g_bubble_bg_custom = false;
static float g_bubble_bg_color[4] = {0.0f, 0.0f, 0.0f, 1.0f};

void wm_window_close(bContext *C, wmWindowManager *wm, wmWindow *win);

/* Forward declarations for the bg override helpers in mixie_chat. */
void mixie_chat_set_bg_override(const float rgba[4]);
void mixie_chat_clear_bg_override();

/* Wrapper draw callbacks that push the custom bg colour into the
 * shared mixie_chat draw path, then clear it afterwards so the
 * regular mixie_chat editor is unaffected. */
/* -------------------------------------------------------------------- */
/** \name Agent Island
 *
 * The island replaces the bubble's former header/body/footer stack: one
 * custom-drawn region paints the status pill, the tab strip and the card,
 * exactly as the artboard draws them. The old regions are left registered
 * but hidden, so nothing else in this file has to learn about the change.
 * \{ */

/**
 * Transparent Blender buttons laid over the painted island.
 *
 * Deliberately real `ui::Button`s rather than a bespoke click operator: that way
 * typing, the caret, selection, IME, hover, tooltips and Enter-to-send are all
 * Blender's existing machinery, and every control invokes an operator the chat
 * already owns. Nothing here implements behaviour — it only positions.
 *
 * Emboss is None so the buttons contribute no pixels; the island's own painter
 * has already drawn every chip, pill and disc underneath them.
 */
/**
 * Region init for the island.
 *
 * Deliberately NOT mixie_chat_main_region_init. That one installs the chat's
 * own click dispatch ahead of Blender's ui::Block handler, and its comment says
 * exactly what that costs: "if a chat hit-target ever overlaps a ui::Block
 * button, the click will be stolen from the button". The island is nothing but
 * ui::Block buttons over a painted surface, so it takes the ui::Block handler and
 * nothing else — no chat hit dispatch, no "Mixie Chat" selection keymap, no
 * View2D (the island does not scroll).
 */

/* Defined below with the other island plumbing; the controls need them here. */
static void agent_bubble_rect_to_region(
    const ARegion *region, const rctf &src, int *r_x, int *r_y, short *r_w, short *r_h);

/** Card-header controls. They live in the top slab's region. */

/**
 * Composer controls — input field, mode toggle, upload and Generate. They live
 * in the bottom slab's region.
 *
 * Two blocks on purpose: the operator buttons are unembossed so they add no
 * pixels over the chips the island has painted, but the prompt field cannot be.
 * `ui_do_but_TEX` ignores a plain click on an unembossed text button (Blender
 * reserves LEFTMOUSE there, entering text editing only on Ctrl+click), and
 * activating it on init does not hold — the button is rebuilt every redraw and
 * comes back inactive.
 */
/** Card-header controls: tab strip + (on the Agent tab) history / new chat. */
static void agent_bubble_island_controls_header(const bContext *C,
                                                ARegion *region,
                                                const AgentIslandLayout *layout,
                                                const AgentIslandState *state)
{
  ui::Block *block = ui::block_begin(
      C, region, "agent_island_hdr", blender::ui::EmbossType::None);
  int bx, by;
  short bw, bh;

  /* Tab strip — stock wm.context_set_enum on wm.mixar_bubble_tab, the same
   * pattern as the mode toggle. Only the tabs with real content are wired;
   * the painter draws the rest as inert. */
  const struct {
    AgentTabId tab;
    const char *value;
    const char *tip;
  } tab_buttons[] = {
      {AGENT_TAB_AGENT, "AGENT", N_("Agent chat")},
      {AGENT_TAB_3D, "THREE_D", N_("3D generation")},
      {AGENT_TAB_IMAGE, "IMAGE", N_("Image generation")},
      {AGENT_TAB_VIDEO, "VIDEO", N_("Video generation")},
      {AGENT_TAB_SPLAT, "SPLAT", N_("Gaussian Splat world generation")},
      {AGENT_TAB_ADDON, "ADDON", N_("Build a Blender add-on with the agent")},
      {AGENT_TAB_GENERATIONS, "GENERATIONS",
       N_("Your generations and connected asset libraries")},
      {AGENT_TAB_QUEUE, "QUEUE", N_("Generation queue")},
  };
  for (const auto &tb : tab_buttons) {
    if (layout->pad) {
      /* The Scribble pad has no tab strip — a zero-size button would still
       * be a button. Forcing the Agent tab at pad-apply time is what keeps
       * the card on the chat while the strip is away. */
      break;
    }
    agent_bubble_rect_to_region(region, layout->tabs[tb.tab].pill, &bx, &by, &bw, &bh);
    /* Sketch and Voice own the viewport. A disabled button does not eat the
     * click, and this strip is in the HEADER, so a press with no button
     * falls through to the window drag. Keep a real button that refuses. */
    if ((state->scribble_armed || state->voice_listening) && state->active_tab != tb.tab) {
      const char *locked_tip = (state->scribble_armed && state->voice_listening) ?
                                   TIP_("Finish sketching or dictating before switching tabs") :
                               state->scribble_armed ?
                                   TIP_("Finish sketching before switching tabs") :
                                   TIP_("Finish dictating before switching tabs");
      uiDefButO(block, ui::ButtonType::But, "mixar.bubble_tab_locked",
                blender::wm::OpCallContext::InvokeDefault, "",
                bx, by, bw, bh, locked_tip);
      continue;
    }
    ui::Button *but = uiDefButO(block, ui::ButtonType::But, "wm.context_set_enum",
                           blender::wm::OpCallContext::InvokeDefault, "",
                           bx, by, bw, bh, TIP_(tb.tip));
    if (but) {
      PointerRNA *op_ptr = ui::button_operator_ptr_ensure(but);
      RNA_string_set(op_ptr, "data_path", "window_manager.mixar_bubble_tab");
      RNA_string_set(op_ptr, "value", tb.value);
    }
  }

  if (agent_ui_tab_shows_chat(AgentTabId(state->active_tab))) {
    if (state->handwriting_available) {
      agent_bubble_rect_to_region(region, layout->hdr_handwriting, &bx, &by, &bw, &bh);
      uiDefButO(block, ui::ButtonType::But, "mixie_chat.ink_toggle",
                blender::wm::OpCallContext::InvokeDefault,
                "", bx, by, bw, bh,
                state->ink_visible ?
                    TIP_("Return to typing; keep viewport annotations") :
                    TIP_("Open handwriting to turn written words into prompt text"));
    }
    agent_bubble_rect_to_region(region, layout->hdr_history, &bx, &by, &bw, &bh);
    uiDefButO(block, ui::ButtonType::But, "mixie_chat.show_history",
              blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
              TIP_("Chat history"));
    agent_bubble_rect_to_region(region, layout->hdr_new_chat, &bx, &by, &bw, &bh);
    uiDefButO(block, ui::ButtonType::But, "mixie_chat.new_session",
              blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
              TIP_("New chat"));
    /* Turn checkpoints: the Python menu lists the snapshots taken before
     * each turn of this chat; a row restores scene and chat to that point. */
    agent_bubble_rect_to_region(region, layout->hdr_checkpoints, &bx, &by, &bw, &bh);
    uiDefButO(block, ui::ButtonType::But, "mixie_chat.show_checkpoints",
              blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
              TIP_("Checkpoints — go back to an earlier turn of this chat"));
    agent_bubble_rect_to_region(region, layout->hdr_rules, &bx, &by, &bw, &bh);
    uiDefButO(block, ui::ButtonType::But, "mixie_chat.add_rules",
              blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
                  TIP_("Rules — edit project and global rules for the agent"));
    agent_bubble_rect_to_region(region, layout->hdr_scenes, &bx, &by, &bw, &bh);
    uiDefButO(block, ui::ButtonType::But, "mixie_chat.show_scene_tabs",
              blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
              TIP_("Scene tabs — this chat's scene; jump to another tab or open a new one"));
  }
  ui::block_end(C, block);
  ui::block_draw(C, block);
}

static void agent_bubble_island_controls_bottom(const bContext *C,
                                                ARegion *region,
                                                const AgentIslandLayout *layout,
                                                const AgentIslandState *state)
{
  Scene *scene = CTX_data_scene(C);
  if (!scene) {
    return;
  }
  PointerRNA scene_ptr = RNA_id_pointer_create(&scene->id);

  ui::Block *block = ui::block_begin(
      C, region, "agent_island", blender::ui::EmbossType::None);
  ui::Block *field_block = ui::block_begin(
      C, region, "agent_island_field", blender::ui::EmbossType::Emboss);

  int bx, by;
  short bw, bh;

  /* --- Prompt field ---
   * Bound to the same scene.mixie_chat_input the chat footer uses, with the
   * same ui::BUT_TEXTEDIT_UPDATE flag — that is what makes Enter submit, via
   * the property's own update callback. */
  /* Exactly ONE field box, always. The WINDOW region hosts the whole-panel
   * field only in the empty state with the canvas DOWN; a strip here then
   * would be a second box for the same property. While the canvas is up that
   * field is not built, so the strip is the only composer there is — and
   * without it a landed transcription has nowhere to appear. */
  const bool window_hosts_field = !state->has_transcript && !state->ink_visible;
  PropertyRNA *input_prop = window_hosts_field ?
                                nullptr :
                                RNA_struct_find_property(&scene_ptr, "mixie_chat_input");
  if (input_prop && !state->ink_visible) {
    /* Clamp the field to its region. The panel can be taller than the slab
     * (Blender reserves a minimum for the main region), and a ui::Button whose rect
     * runs past its region does not simply get cropped — it stops drawing its
     * text at all, which is what made the ghost text and typing invisible. */
    agent_bubble_rect_to_region(region, layout->input, &bx, &by, &bw, &bh);
    /* Clamp to this region — the empty-state field spans the whole panel,
     * whose top edge lies a min-height sliver above the TOOLS region, and a
     * ui::Button poking past its region stops drawing its text entirely. */
    {
      const int region_h = BLI_rcti_size_y(&region->winrct) + 1;
      if (by < 0) {
        bh = short(bh + by);
        by = 0;
      }
      if (by + bh > region_h) {
        bh = short(region_h - by);
      }
    }
    ui::Button *input_but = uiDefButR(field_block, ui::ButtonType::Text, "", bx, by, bw, bh,
                                 &scene_ptr, "mixie_chat_input", -1, 0.0f, 0.0f,
                                 nullptr);
    if (input_but) {
      /* Keep the inset composer charcoal even while native text editing selects it. */
      ui::button_color_set(input_but, ui::theme::theme_get()->space_mixie_chat.chat_input_bg);
      /* Placeholder on the BUTTON: painting it separately put the ghost text at
       * the artboard's x while Blender drew the caret at the field's own text
       * origin — two places for one thing. */
      ui::button_placeholder_set(input_but, state->placeholder);
      ui::button_flag_enable(input_but, ui::BUT_ACTIVATE_ON_INIT_NO_SELECT);
      ui::button_flag_enable(input_but, ui::BUT_TEXTEDIT_UPDATE);
      /* Draft editing has its own native text undo. Committing even an
       * untouched auto-focused field must not push document undo: opening
       * Checkpoints would otherwise look like a scene edit after restore. */
      ui::button_flag_disable(input_but, ui::BUT_UNDO);
    }
  }

  agent_bubble_rect_to_region(region, layout->chip_upload, &bx, &by, &bw, &bh);
  /* A small menu (context_folder/ui/menus/attach_menu.py): any files through
   * `mixie_chat.add_image_from_file` (images become pills, models import,
   * everything else becomes a context-file chip), or a folder the agent uses
   * as context. Dropping a file on the island still attaches it. */
  uiDefButO(block, ui::ButtonType::But, "mixie_chat.attach",
            blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
            TIP_("Attach files or a folder the agent can use as context"));

  /* --- Scribble chips, right of Upload ---
   * The same operators the chat header binds (space_mixie_chat/ui/header.py):
   * the toggle arms viewport annotation only; the reading dropdown is
   * a stock wm.context_menu_enum over wm.mixar_mark_intent (the panes' own
   * dropdown idiom), and Clear is mixar.scribble_mark_clear. */
  if (state->scribble_available) {
    agent_bubble_rect_to_region(region, layout->chip_scribble, &bx, &by, &bw, &bh);
    uiDefButO(block, ui::ButtonType::But, "mixar.scribble_toggle",
              blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
              state->scribble_armed ?
                  TIP_("Finish drawing and show the sketch preview in chat (Esc). Add instructions, then Send") :
                  TIP_("Draw what to build or circle what to change. Click Done to preview, then Send"));

    if (state->scribble_armed || state->mark_count > 0) {
      agent_bubble_rect_to_region(region, layout->chip_reading, &bx, &by, &bw, &bh);
      ui::Button *reading_but = uiDefButO(
          block, ui::ButtonType::But, "wm.context_menu_enum",
          blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
          TIP_("Draw to build creates the shape you sketch. Point to edit shows where "
               "to apply your chat instructions. Tab switches while drawing"));
      if (reading_but) {
        PointerRNA *op_ptr = ui::button_operator_ptr_ensure(reading_but);
        RNA_string_set(op_ptr, "data_path", "window_manager.mixar_mark_intent");
      }

      if (!state->scribble_armed) {
        agent_bubble_rect_to_region(region, layout->chip_clear, &bx, &by, &bw, &bh);
        uiDefButO(block, ui::ButtonType::But, "mixar.scribble_mark_clear",
                  blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
                  TIP_("Discard the unsent drawing and its preview"));
      }
    }
  }

  /* --- Voice, right of Scribble ---
   * The one toggle every surface binds (space_mixie_chat/ui/operators/
   * voice_ops.py); registered only where the platform has a recogniser. */
  if (state->voice_available) {
    agent_bubble_rect_to_region(region, layout->chip_voice, &bx, &by, &bw, &bh);
    uiDefButO(block, ui::ButtonType::But, "mixie_chat.voice_toggle",
              blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
              state->voice_capturing ?
                  TIP_("Stop dictating and insert the words (or release Option/Alt). Shift-click cancels") :
              state->voice_listening ?
                  TIP_("Click to cancel voice input") :
                  TIP_("Hold left Option (Mac) or left Alt (Windows) in a text field to dictate, release to finish. Click to start or stop; Shift-click cancels"));
  }

  /* --- Auto, right of Voice ---
   * Flips scene.mixie_chat_auto_mode (space_mixie_chat/ui/operators/
   * chat_special_ops.py); core/composer_send.py stamps the flag on every
   * send while it is set. Nothing is persisted server-side. */
  agent_bubble_rect_to_region(region, layout->chip_auto, &bx, &by, &bw, &bh);
  uiDefButO(block, ui::ButtonType::But, "mixie_chat.toggle_auto_mode",
            blender::wm::OpCallContext::InvokeDefault, "", bx, by, bw, bh,
            state->auto_mode ?
                TIP_("Auto mode is on: the agent decides open choices itself and never asks. "
                     "Click to let it ask again") :
                TIP_("Auto mode: the agent decides open choices itself instead of asking you, "
                     "and lists its decisions in the summary"));

  /* --- The model chip, right of Auto: one button opening the model card ---
   * (agent_ui_provider.cc). Absent until the Python half registers the
   * mirror; an empty rect means the budget dropped it. */
  agent_bubble_provider_buttons(C, block, region, *layout, *state);
  /* The engine chip, right of the model chip: one button opening the engine
   * card (agent_ui_engine.cc). */
  agent_bubble_engine_buttons(C, block, region, *layout, *state);

  if (!agent_bubble_references_visible(C)) {
    agent_bubble_send_button(C, region, block, *layout, *state);
  }

  ui::block_end(C, field_block);
  ui::block_draw(C, field_block);
  if (input_prop) {
    /* The field exists this frame; consume a restore focus request now
     * rather than waiting on the 0.1s hover pump. */
    agent_bubble_composer_focus_if_pending(const_cast<bContext *>(C));
  }

  /* The canvas continues over the composer, so a stroke that runs off the
   * transcript does not stop at the region seam.
   *
   * It covers this region's whole share of the PANEL — full panel width, from
   * the region's top edge down to the chip row. Pinned to the input line's own
   * rect instead, it left a strip of bare panel above it and another below,
   * and sat six pixels inside the transcript's left and right edges: three
   * straight lines ruled across the Scribble pad exactly where the writing
   * surface was supposed to be continuous. The chips below are controls, not
   * writing surface, and keep their own ground.
   *
   * The lattice is anchored at the TRANSCRIPT region's origin — the same
   * offset mixie_chat_draw_ink_strokes_for_region uses for the strokes — so
   * the dots line up across the seam instead of restarting at this region's
   * corner. */
  if (state->ink_visible) {
    int panel_x, panel_y;
    short panel_w, panel_h;
    agent_bubble_rect_to_region(region, layout->panel, &panel_x, &panel_y, &panel_w, &panel_h);
    int chip_x, chip_y;
    short chip_w, chip_h;
    agent_bubble_rect_to_region(region, layout->chip_upload, &chip_x, &chip_y, &chip_w, &chip_h);

    rctf canvas;
    BLI_rctf_init(&canvas,
                  float(panel_x),
                  float(panel_x + panel_w),
                  float(chip_y + chip_h),
                  float(BLI_rcti_size_y(&region->winrct) + 1));
    if (canvas.xmax > canvas.xmin && canvas.ymax > canvas.ymin) {
      float ox = 0.0f;
      float oy = 0.0f;
      if (ScrArea *area = CTX_wm_area(C)) {
        if (const ARegion *main_region = mixie_chat_ink_area_main_region(area)) {
          ox = float(main_region->winrct.xmin - region->winrct.xmin);
          oy = float(main_region->winrct.ymin - region->winrct.ymin);
        }
      }
      mixie_chat_ink_draw_canvas(&canvas, UI_SCALE_FAC, ox, oy, 1.0f);
    }
  }

  ui::block_end(C, block);
  ui::block_draw(C, block);
}

/** True when this draw belongs to the small floating status-pill window.
 *
 * Identity first: the Scribble pad narrows the island well below the pill's
 * old width heuristic, which would have routed every island draw to the pill
 * capsule (and painted a miniature island into the pill). The width test
 * survives only for a bubble whose pill was never created. */
static bool agent_bubble_window_is_pill(const bContext *C)
{
  const wmWindow *win = CTX_wm_window(C);
  if (!win) {
    return true;
  }
  if (g_pill_ghostwin != nullptr && win->runtime->ghostwin != nullptr) {
    return win->runtime->ghostwin == g_pill_ghostwin;
  }
  return WM_window_native_pixel_x(win) < AGENT_BUBBLE_MIN_WIDTH;
}

bool ED_agent_bubble_is_attachment_destination(const wmWindow *window)
{
  return window && !g_bubble_minimise_pending &&
         window->runtime->ghostwin == (g_bubble_minimised ? g_pill_ghostwin : g_bubble_ghostwin);
}

bool agent_bubble_is_resting_pill_window(const wmWindow *win)
{
  return g_bubble_minimised && win && g_pill_ghostwin &&
         win->runtime->ghostwin == g_pill_ghostwin;
}

bool ED_agent_bubble_is_resting_pill(const bContext *C)
{
  return agent_bubble_is_resting_pill_window(CTX_wm_window(C));
}

bool ED_agent_bubble_is_minimised_window(const wmWindow *window)
{
#if defined(__APPLE__) || defined(_WIN32)
  return g_bubble_minimised && window && window->runtime->ghostwin &&
         window->runtime->ghostwin == g_bubble_ghostwin &&
         window->runtime->ghostwin != g_pill_ghostwin;
#else
  (void)window;
  return false;
#endif
}

void agent_bubble_return_key_to_host()
{
#if defined(__APPLE__) || defined(_WIN32)
  if (g_host_ghostwin != nullptr) {
    Mixar_WindowMakeKey(g_host_ghostwin);
  }
#endif
}

/**
 * Scribble pad unit ratio for `win`: 0 when the island is not padded, else
 * the factor that turns the width-derived island unit into the unit the
 * island has at its DEFAULT width. The pad is narrower than the island, and
 * a unit derived from ITS width would shrink every label and chip with it —
 * a writing pad whose composer text got smaller as the pad got narrower.
 * Logical width comes from the OS window, so a pad the user resized by hand
 * keeps the same unit too.
 */
static float agent_bubble_pad_ratio(const wmWindow *win)
{
  if (!g_bubble_pad_active || !win || win->runtime->ghostwin != g_bubble_ghostwin) {
    return 0.0f;
  }
  int logical_w = 0;
  int logical_h = 0;
#if defined(__APPLE__) || defined(_WIN32)
  if (!Mixar_WindowGetContentSize(win->runtime->ghostwin, &logical_w, &logical_h)) {
    logical_w = 0;
  }
#endif
  if (logical_w <= 0) {
    logical_w = win->sizex;
  }
  if (logical_w <= 0) {
    return 0.0f;
  }
  return float(AGENT_BUBBLE_DEFAULT_WIDTH) / float(logical_w);
}

/** Backdrop for ONE region — never a framebuffer-wide clear.
 *
 * The bed covers every pixel of the region every frame. On a translucent
 * window the write replaces the previous pixels with a premultiplied wash;
 * ordinary alpha blending cannot lower a previous opaque destination alpha.
 * The native compositor places the wash over its frost. The opaque path still
 * fills the rect so a composite in the resize gap cannot show a bare
 * backdrop. */
static void agent_bubble_fill_region_backdrop(const ARegion *region)
{
  rctf r;
  r.xmin = 0.0f;
  r.ymin = 0.0f;
  r.xmax = float(BLI_rcti_size_x(&region->winrct) + 1);
  r.ymax = float(BLI_rcti_size_y(&region->winrct) + 1);
  if (agent_bubble_island_bed_is_transparent()) {
    /* A replacement bed, unlike alpha blending, must premultiply itself. */
    float wash[4] = AGENT_COL_GLASS_WASH;
#if defined(WIN32) || defined(__linux__)
    agent_bubble_composited_island_wash(wash);
#endif
    agent_bubble_replace_frost_wash(&r, wash);
    return;
  }
  const float backdrop[4] = {0.0f, 0.0f, 0.0f, 1.0f};
  GPU_blend(GPU_BLEND_NONE);
  ui::draw_roundbox_corner_set(ui::CNR_ALL);
  ui::draw_roundbox_4fv(&r, true, 0.0f, backdrop);
}

/**
 * Drop the chat's cached message rects for the bubble's space.
 *
 * The island's WINDOW region is shared between the transcript and the panes,
 * and the chat's hit tests read a cache the pane never refreshes. Leaving it
 * populated on a pane tab is what let a click land on the copy chip of a
 * message that is no longer drawn.
 */
static void agent_bubble_clear_chat_layout_cache(const bContext *C)
{
  ScrArea *area = CTX_wm_area(C);
  if (!area || area->spacetype != SPACE_AGENT_BUBBLE) {
    return;
  }
  if (SpaceMixieChat *smixie = area->spacedata.first_as<SpaceMixieChat>()) {
    mixie_chat_clear_layout_cache(smixie);
  }
}

/**
 * Resolve the island against the whole window without changing GPU state.
 * The drawing wrapper below translates each region's slice into place.
 *
 * Every region paints the entire island; each one's scissor keeps only its own
 * band. That is what lets the card enclose the transcript without any code
 * cutting the card into pieces — there is still exactly one layout and one
 * painter.
 */
bool agent_bubble_island_layout_get(const bContext *C,
                                      AgentIslandState *r_state,
                                      AgentIslandLayout *r_layout)
{
  const wmWindow *win = CTX_wm_window(C);
  if (!win) {
    return false;
  }

  /* The island belongs to the BUBBLE window only.
   *
   * ED_area_init recreates any region the spacetype registers, so the pill's
   * area keeps growing the island's slabs back after they are pruned. With a
   * self-calibrating scale the island is "valid" at any size, so it happily
   * drew a miniature of itself into the 180x50 pill — that is the grey slab
   * that alternated with the status capsule and read as the pill blinking. */
  if (agent_bubble_window_is_pill(C)) {
    return false;
  }

  agent_ui_state_gather(C, r_state);
  /* WM_window_native_pixel_*, deliberately.
   *
   * These report double wmWindow::sizex/sizey on a retina display, and that
   * factor is exactly the one the region's own drawing space uses — swapping
   * in win->sizex/sizey (which look "correct" next to the Python-reported
   * region sizes) makes the island vanish entirely. The two spaces are not
   * interchangeable here; verify any change to this line by LOOKING at the
   * bubble, not by comparing numbers. */
  /* The input collapses to a strip whenever the WINDOW region is NOT hosting
   * the whole-panel field — with a transcript, and equally while the ink
   * canvas is up, because that field is deliberately not built then (its
   * embossed chrome would cover the canvas). Passing has_transcript alone
   * left the empty state laying the field across the whole panel while
   * nothing drew it, so the island had NO composer at all: handwriting was
   * recognized and written to mixie_chat_input with no box on screen to show
   * it, and it only appeared once Scribble was closed. */
  const bool input_is_strip = r_state->has_transcript || r_state->ink_visible;
  /* Scribble pad: the unit comes from the island's default width (the pad
   * is narrower, its text must not be), the geometry from the pad's own. */
  const float pad_ratio = agent_bubble_pad_ratio(win);
  const int px_w = WM_window_native_pixel_x(win);
  const int unit_w = (pad_ratio > 0.0f) ? int(float(px_w) * pad_ratio + 0.5f) : px_w;
  const int pad_real_w = (pad_ratio > 0.0f) ? px_w : 0;
  const int input_lines = input_is_strip ?
                              agent_ui_composer_visual_lines(
                                  r_state->input_text,
                                  agent_ui_composer_wrap_width_px(unit_w, pad_real_w)) :
                              1;
  agent_ui_layout_build(unit_w,
                        WM_window_native_pixel_y(win),
                        AgentTabId(r_state->active_tab),
                        r_state->agent_mode,
                        input_is_strip,
                        r_layout,
                        pad_real_w,
                        input_lines);
  agent_ui_layout_fit_controls(*r_layout, *r_state);
  if (agent_bubble_references_visible(C)) {
    r_layout->input.xmax = float(px_w) - AGENT_REFERENCE_COLUMN_W * r_layout->scale -
                           16.0f * r_layout->scale;
  }
  if (!r_layout->valid) {
    return false;
  }

  return true;
}

static bool agent_bubble_island_begin(const bContext *C, const ARegion *region,
                                     AgentIslandState *r_state, AgentIslandLayout *r_layout)
{
  if (!agent_bubble_island_layout_get(C, r_state, r_layout)) {
    return false;
  }
  GPU_matrix_push();
  GPU_matrix_translate_2f(-float(region->winrct.xmin), -float(region->winrct.ymin));
  return true;
}

static void agent_bubble_island_end()
{
  GPU_matrix_pop();
}

/** Window-space rect -> this region's local coordinates, for ui::Button placement. */
static void agent_bubble_rect_to_region(const ARegion *region,
                                        const rctf &src,
                                        int *r_x,
                                        int *r_y,
                                        short *r_w,
                                        short *r_h)
{
  *r_x = int(src.xmin) - region->winrct.xmin;
  *r_y = int(src.ymin) - region->winrct.ymin;
  *r_w = short(BLI_rctf_size_x(&src));
  *r_h = short(BLI_rctf_size_y(&src));
}

/* Defined further down, next to the other window-sizing helpers; the island's
 * layout pass needs it before that point. */
static void bubble_force_size_and_refresh(bContext *C, void *ghostwin, int width, int height);
#if defined(__APPLE__) || defined(_WIN32) || defined(__linux__)
static void bubble_sync_wm_window_size(bContext *C,
                                       void *ghostwin,
                                       int fallback_width,
                                       int fallback_height);
#endif
static void agent_bubble_sync_chrome_sizes(const bContext *C);

/* -------------------------------------------------------------------- */
/** \name Island regions
 *
 * The island is one design cut into three regions so the transcript can live
 * INSIDE the card and scroll: the messages need a real RGN_TYPE_WINDOW (they
 * are drawn by mixie chat's renderer, which owns the whole region and its
 * View2D and cannot be confined to a sub-rect).
 *
 *   CHANNELS (top)  status pill, tab strip, card header
 *   WINDOW  (mid)   the card's inner panel — transcript, scrollable
 *   TOOLS   (bottom) input line, chip row, card foot
 *
 * All three paint the SAME layout, built in window space and translated by
 * each region's own origin; the region scissor keeps only its band. So the
 * card's border, gradient and panel stay one continuous drawing.
 * \{ */

/**
 * Grow the bubble once, the first time a conversation exists, so the
 * transcript band has room. Layout pass, not draw — no writes while painting.
 */
static void agent_bubble_island_region_layout(const bContext *C, ARegion * /*region*/)
{
  const Scene *scene = CTX_data_scene(C);
  wmWindow *win = CTX_wm_window(C);
  if (!scene || !win || !win->runtime->ghostwin) {
    return;
  }
  if (agent_bubble_window_is_pill(C)) {
    return;
  }

  PointerRNA scene_ptr = RNA_id_pointer_create(&const_cast<Scene *>(scene)->id);
  PropertyRNA *messages = RNA_struct_find_property(&scene_ptr, "mixie_chat_messages");
  const bool has_conversation =
      messages && RNA_property_collection_length(&scene_ptr, messages) > 0;

  /* Not while padded: the grow-once would drag the pad back to the island's
   * default width. The latch stays unset so it still fires once the pad has
   * been restored. */
  const bool overlay_open = mixie_chat_rules_read_visible(CTX_wm_manager(C)) ||
                            mixie_chat_history_read_visible(CTX_wm_manager(C));
  if ((has_conversation || overlay_open) && !g_bubble_grown_for_chat && !g_bubble_pad_active) {
    g_bubble_grown_for_chat = true;
#if defined(__APPLE__) || defined(_WIN32) || defined(__linux__)
    const int floor = AGENT_BUBBLE_DEFAULT_HEIGHT + AGENT_BUBBLE_TRANSCRIPT_HEIGHT;
    /* Logical units, like the floor. wmWindow::sizey holds physical pixels on Windows:
     * at 200% scaling the 230 empty window reads 460 and never grew. */
    int width = 0, height = 0;
    if (Mixar_WindowGetContentSize(win->runtime->ghostwin, &width, &height) && height < floor) {
      agent_bubble_request_resize(C, floor, floor);
    }
#endif
  }

  /* NO per-tab resizing: the window jumping sizes between tabs read as
   * inconsistency. Panes adapt to the window instead — each computes its
   * params strip first and gives the prompt box whatever remains (the pane
   * kit's layout contract), and the user resizes if they want more room. */
}

/* The transcript region's layout: the grow-once latch above, then the chat
 * editor's own layout pass (View2D setup, auto-scroll bookkeeping). */
static void agent_bubble_transcript_region_layout(const bContext *C, ARegion *region)
{
  agent_bubble_island_region_layout(C, region);
  if (!agent_bubble_window_is_pill(C)) {
    agent_bubble_sync_chrome_sizes(C);
    mixie_chat_main_region_layout(C, region);
  }
}

static void agent_bubble_island_region_draw(const bContext *C, ARegion *region)
{
  /* Never paint into the pill's window — its own header draws the capsule. */
  if (agent_bubble_window_is_pill(C)) {
    return;
  }

  /* Pane tabs: the card shows the queue / a generation pane instead of the
   * chat (Agent and Add-on both take the chat path below). */
  {
    AgentIslandState tab_probe{};
    agent_ui_tab_probe(C, &tab_probe);
    if (!agent_ui_tab_shows_chat(AgentTabId(tab_probe.active_tab))) {
      /* The transcript is not drawn below, so its per-message rects would
       * otherwise stay live over the pane that replaced it — the chat's hit
       * tests are a CACHE, not a re-derivation, and every one of them walks
       * it. Dropping it here is what makes a stale copy chip unhittable even
       * if some other path reaches the chat dispatch. Idempotent: the cache
       * is empty from the second frame of a pane tab onward. */
      agent_bubble_clear_chat_layout_cache(C);
      agent_bubble_fill_region_backdrop(region);
      AgentIslandState state;
      AgentIslandLayout layout;
      if (agent_bubble_island_begin(C, region, &state, &layout)) {
        agent_ui_draw_island(region, &layout, &state);
        agent_bubble_island_end();
        rctf panel_region = layout.panel;
        BLI_rctf_translate(&panel_region,
                           -float(region->winrct.xmin),
                           -float(region->winrct.ymin));
        /* The layout's unit — width-derived normally, the island's default
         * unit on the Scribble pad — never a second derivation here. */
        const float u = layout.scale;
        if (agent_bubble_references_visible(C)) {
          panel_region.xmax = float(region->winx) - 6.0f * u;
        }
        if (tab_probe.active_tab == AGENT_TAB_QUEUE) {
          agent_ui_queue_draw(C, region, panel_region, u);
        }
        else if (tab_probe.active_tab == AGENT_TAB_SPLAT) {
          agent_ui_tabsplat_draw(C, region, panel_region, u);
        }
        else if (ELEM(tab_probe.active_tab, AGENT_TAB_IMAGE, AGENT_TAB_VIDEO)) {
          agent_ui_tabmedia_draw(C, region, panel_region, u);
        }
        else if (tab_probe.active_tab == AGENT_TAB_3D) {
          agent_ui_tab3d_draw(C, region, panel_region, u);
        }
        else if (tab_probe.active_tab == AGENT_TAB_GENERATIONS) {
          agent_ui_generations_draw(C, region, panel_region, u);
        }
      }
      return;
    }
  }

  /* A pending asset question (the agent found several close matches in the
   * user's trained library) replaces the transcript with ONLY its picks, as a
   * Library-style grid — `agent_ui_asset_picker.cc`. It is drawn exactly like
   * a pane tab: the transcript's per-message rects are dropped (its hit tests
   * are a cache) and the chat's click dispatch stands down on the same
   * predicate (`mixie_chat_main_region.cc`). The composer below stays, so a
   * typed answer still works — and an EMPTY send accepts the selected pick
   * (`chat_ops.py`). Answering clears the question and the transcript
   * returns on the next draw; nothing has to be torn down. The user's own
   * modal surfaces (rules, past chats, ink) are not replaced —
   * `mixie_chat_asset_picker_shown` stands down while one is open. */
  {
    MixieAssetPicker picker;
    if (mixie_chat_asset_picker_shown(C, &picker)) {
      /* Closing edges of the chat's modal runtimes, as the empty state runs
       * them: with visibility false they draw nothing and only reset. */
      mixie_chat_draw_ink_overlay(C, region);
      mixie_chat_draw_rules_overlay(C, region);
      mixie_chat_draw_history_overlay(C, region);
      agent_bubble_clear_chat_layout_cache(C);
      agent_bubble_fill_region_backdrop(region);
      AgentIslandState state;
      AgentIslandLayout layout;
      if (agent_bubble_island_begin(C, region, &state, &layout)) {
        agent_ui_draw_island(region, &layout, &state);
        agent_bubble_island_end();
        /* The TRANSCRIPT slice, not the whole panel: with a conversation the
         * composer strip and the chip row live in the TOOLS region below,
         * and the region scissor keeps only this band. The pane tabs draw on
         * `layout.panel` because the composer collapses under them; here it
         * stays, and a foot-anchored "Use This Asset" laid out against the
         * panel's bottom fell into the TOOLS band and was never seen. */
        rctf picker_region = layout.transcript;
        BLI_rctf_translate(&picker_region,
                           -float(region->winrct.xmin),
                           -float(region->winrct.ymin));
        const float u = layout.scale;
        if (agent_bubble_references_visible(C)) {
          picker_region.xmax = float(region->winx) - 6.0f * u;
        }
        agent_ui_asset_picker_draw(C, region, picker_region, u, picker);
      }
      return;
    }
  }

  /* The transcript region IS the card's inner panel: the chat editor's whole
   * proven draw path (messages, overlays, View2D scrolling) runs against this
   * region unmodified. With no conversation the region is only the min-height
   * sliver above the whole-panel input field — paint bare panel fill, no chat
   * (the ghost text is the design's empty state, not the greeting). */
  float panel_bg[4];
  agent_bubble_island_panel_color(panel_bg);
  bool draw_chat = false;
  if (const Scene *scene = CTX_data_scene(C)) {
    PointerRNA scene_ptr = RNA_id_pointer_create(&const_cast<Scene *>(scene)->id);
    PropertyRNA *messages = RNA_struct_find_property(&scene_ptr, "mixie_chat_messages");
    draw_chat = messages && RNA_property_collection_length(&scene_ptr, messages) > 0;
  }
  /* Scribble's ink canvas is painted at the end of mixie_chat_main_region_draw,
   * so with a transcript it simply appears over the messages. With NO
   * transcript this region is the whole-panel prompt field, an embossed
   * ui::Button whose chrome would cover the canvas — so while the canvas is
   * open the field is not built at all and the canvas is painted over the
   * bare panel instead. Events already reach the ink handler: this region
   * runs the chat editor's own mixie_chat_main_region_init. */
  AgentIslandState empty_probe;
  agent_ui_state_gather(C, &empty_probe);
  const bool ink_canvas_open = empty_probe.ink_visible;
  if (draw_chat || mixie_chat_rules_read_visible(CTX_wm_manager(C)) ||
      mixie_chat_history_read_visible(CTX_wm_manager(C)))
  {
#if defined(WIN32) || defined(__linux__)
    const float transcript_wash[4] = AGENT_COL_GLASS_WASH;
    agent_bubble_composited_transcript_color(panel_bg, transcript_wash);
#endif
    mixie_chat_set_bg_override(panel_bg);
    mixie_chat_main_region_draw(C, region);
    mixie_chat_clear_bg_override();
  }
  else if (ink_canvas_open) {
    mixie_chat_draw_rules_overlay(C, region);
    rctf r;
    r.xmin = 0.0f;
    r.ymin = 0.0f;
    r.xmax = float(BLI_rcti_size_x(&region->winrct) + 1);
    r.ymax = float(BLI_rcti_size_y(&region->winrct) + 1);
    GPU_blend(GPU_BLEND_NONE);
    ui::draw_roundbox_corner_set(ui::CNR_ALL);
    if (agent_bubble_island_bed_is_transparent()) {
      /* Roundboxes enable alpha blending internally; the native bed must
       * replace its pixels, just as it does for the empty prompt. */
      agent_bubble_fill_region_backdrop(region);
    }
    else {
      ui::draw_roundbox_4fv(&r, true, 0.0f, panel_bg);
    }
    mixie_chat_draw_ink_overlay(C, region);
  }
  else {
    /* Empty state: this region IS the whole-panel input field. Paint the
     * panel fill, then lay the embossed field ui::Button over the full region —
     * mixie_chat_main_region_init installed UI_region_handlers, so the block
     * dispatches normally. The composer skips its input strip in this state
     * (agent_bubble_island_controls_bottom), keeping exactly ONE field box.
     *
     * The canvas's CLOSING edge is run here first. mixie_chat_draw_ink_overlay
     * is the only writer of rt->ink_overlay_active, and with a transcript it
     * runs unconditionally at the end of mixie_chat_main_region_draw — but in
     * this state nothing draws the chat, so skipping it once the canvas is
     * down left the latch stuck at true: mixie_chat_ink_handle_event then
     * consumed every press and keystroke over the field for an invisible
     * canvas, and the stylus auto-open (which stands down while "already
     * open") never fired again. With visibility false the call draws nothing
     * — it resets the runtime and drops the idle timer, which is the point. */
    mixie_chat_draw_ink_overlay(C, region);
    agent_bubble_fill_region_backdrop(region);
    /* Clear modal runtimes on the closing edge before restoring the field. */
    mixie_chat_draw_rules_overlay(C, region);
    mixie_chat_draw_history_overlay(C, region);

    rctf r;
    r.xmin = 0.0f;
    r.ymin = 0.0f;
    r.xmax = float(BLI_rcti_size_x(&region->winrct) + 1);
    r.ymax = float(BLI_rcti_size_y(&region->winrct) + 1);
    GPU_blend(GPU_BLEND_NONE);
    ui::draw_roundbox_corner_set(ui::CNR_ALL);
    float fill[4];
    agent_bubble_island_panel_color(fill);
    if (!agent_bubble_island_bed_is_transparent()) {
      ui::draw_roundbox_4fv(&r, true, 0.0f, fill);
    }

    Scene *scene_mut = CTX_data_scene(C);
    if (scene_mut) {
      PointerRNA scene_ptr = RNA_id_pointer_create(&scene_mut->id);
      if (RNA_struct_find_property(&scene_ptr, "mixie_chat_input")) {
        ui::Block *field_block = ui::block_begin(
            C, region, "agent_island_field_panel", blender::ui::EmbossType::Emboss);
        const int rw = BLI_rcti_size_x(&region->winrct) + 1;
        const int rh = BLI_rcti_size_y(&region->winrct) + 1;
        /* Panel side margins so the field's chrome aligns with the chips. */
        AgentIslandState st;
        AgentIslandLayout lay;
        int fx = 0;
        short fw = short(rw);
        if (agent_bubble_island_begin(C, region, &st, &lay)) {
          agent_bubble_island_end(); /* only needed the layout */
          fx = int(lay.input.xmin) - region->winrct.xmin;
          fw = short(BLI_rctf_size_x(&lay.input));
        }
        /* Whole-region field — the design's "the panel IS the prompt".
         * Blender's multiline text path (Text + TEXTEDIT_UPDATE + tall rect)
         * renders top-left with a text-height caret, so full height is
         * correct; a top-strip variant read as "just a thin bar". */
        ui::Button *input_but = uiDefButR(field_block, ui::ButtonType::Text, "",
                                     fx, 0, fw, short(rh),
                                     &scene_ptr, "mixie_chat_input", -1, 0.0f, 0.0f,
                                     nullptr);
        if (input_but) {
          ui::button_placeholder_set(input_but, empty_probe.placeholder);
          ui::button_flag_enable(input_but, ui::BUT_ACTIVATE_ON_INIT_NO_SELECT);
          ui::button_flag_enable(input_but, ui::BUT_TEXTEDIT_UPDATE);
          /* Drafts use native text undo, never the document's undo stack. */
          ui::button_flag_disable(input_but, ui::BUT_UNDO);
          /* Emboss is required for clicks, but its default inner is opaque
           * #121212. When frost is showing, recolour the chrome as a wash
           * (but->col[3] == 0 means "no override", so this cannot be 0). */
          if (agent_bubble_island_bed_is_transparent()) {
            const uchar wash[4] = AGENT_COL_GLASS_FIELD_UCHAR;
            ui::button_color_set(input_but, wash);
          }
        }
        ui::block_end(C, field_block);
        ui::block_draw(C, field_block);
        agent_bubble_composer_focus_if_pending(const_cast<bContext *>(C));
      }
    }
  }

  /* Side frame: the card gradient's edges and the credits ring cross this
   * region. Paint the full island restricted to the two side strips outside
   * the panel, so the border stays one continuous drawing with the chrome
   * regions above and below. */
  AgentIslandState state;
  AgentIslandLayout layout;
  if (agent_bubble_island_begin(C, region, &state, &layout)) {
    const float region_w = float(BLI_rcti_size_x(&region->winrct) + 1);
    const float region_h = float(BLI_rcti_size_y(&region->winrct) + 1);
    const float left_w = layout.panel.xmin - float(region->winrct.xmin);
    const float right_x = layout.panel.xmax - float(region->winrct.xmin);
    GPU_scissor_test(true);
    if (left_w > 0.0f) {
      GPU_scissor(0, 0, int(left_w), int(region_h));
      agent_ui_draw_island(region, &layout, &state);
    }
    if (right_x < region_w) {
      GPU_scissor(int(right_x), 0, int(region_w - right_x) + 1, int(region_h));
      agent_ui_draw_island(region, &layout, &state);
    }
    GPU_scissor_test(false);
    agent_bubble_island_end();
  }
}

/**
 * Keep the chrome slabs sized to the island scale. The island's unit is
 * width-derived (window_w / 1310 artboard units), so a width change must
 * re-derive both slab heights; region->sizey is in LOGICAL px (Blender
 * multiplies by the window scale). Runs on the TOOLS region's layout pass,
 * which also syncs the HEADER — headers get no layout callback of their own.
 */
static void agent_bubble_sync_chrome_sizes(const bContext *C)
{
  wmWindow *win = CTX_wm_window(C);
  ScrArea *area = CTX_wm_area(C);
  if (!win || !area || agent_bubble_window_is_pill(C)) {
    return;
  }
  agent_bubble_references_sync(C);
  const float scale = UI_SCALE_FAC > 0.0f ? UI_SCALE_FAC : 1.0f;
  /* Same unit rule as agent_ui_layout_build, including the Scribble pad's
   * default-width unit — a slab sized from the pad's own width would leave
   * the composer strip too short for the text it must show. */
  const float pad_ratio = agent_bubble_pad_ratio(win);
  const float u_logical = (float(WM_window_native_pixel_x(win)) / scale) /
                          float(AGENT_ISLAND_W) * ((pad_ratio > 0.0f) ? pad_ratio : 1.0f);
  /* Top chrome: island top -> panel top. Bottom: panel-bottom gap + input
   * strip + gap + chip row + card foot padding. Same unit math as
   * agent_ui_layout_build — keep in sync with the AGENT_* tokens. Runs from
   * the WINDOW region's layout: the TOOLS region can bootstrap-collapse to
   * 1px (too small -> invisible -> its own layout never runs), so it cannot
   * be trusted to fix itself. */
  AgentIslandState tab_probe;
  agent_ui_state_gather(C, &tab_probe);
  const int panel_top = int(agent_ui_panel_top(AgentTabId(tab_probe.active_tab)));
  /* The pad has no tab strip: its top band is just the card header. */
  const int top_units = (pad_ratio > 0.0f) ?
                            (panel_top - (AGENT_CARD_Y - AGENT_PAD_TOP_INSET)) :
                            (panel_top - AGENT_ISLAND_TOP);
  /* Strip height is filled in after state gather — a 1-line default here
   * would leave TOOLS short of a 2–4 line draft and clip the extra lines. */
  int bottom_units = AGENT_TRANSCRIPT_GAP + AGENT_INPUT_H + AGENT_INPUT_GAP + AGENT_CHIP_H +
                     AGENT_CARD_PAD_BOTTOM;

  /* With no conversation the field IS the panel, so the TOOLS region grows to
   * cover everything below the header except the sliver Blender reserves as
   * the WINDOW region's minimum (painted as bare panel fill). */
  bool has_conversation = false;
  if (const Scene *scene = CTX_data_scene(C)) {
    PointerRNA scene_ptr = RNA_id_pointer_create(&const_cast<Scene *>(scene)->id);
    PropertyRNA *messages = RNA_struct_find_property(&scene_ptr, "mixie_chat_messages");
    has_conversation = messages &&
                       RNA_property_collection_length(&scene_ptr, messages) > 0;
  }
  const int header_logical = int(float(top_units) * u_logical + 0.5f);
  const int win_logical_h = int(float(WM_window_native_pixel_y(win)) / scale);
  /* With no conversation the whole-panel field lives in the WINDOW region
   * (which then spans exactly the panel above the chips — one box, no
   * sliver), so TOOLS holds only the chip row + card foot. */
  const int bottom_units_empty = AGENT_INPUT_GAP + AGENT_CHIP_H + AGENT_CARD_PAD_BOTTOM;

  /* Non-Agent tabs draw their entire pane inside the WINDOW region — panes
   * like the 3D tab pin rows to the panel FOOT, which the Agent tab's TOOLS
   * band would clip — so TOOLS keeps only the card-foot sliver there. */
  const bool agent_tab_active = agent_ui_tab_shows_chat(AgentTabId(tab_probe.active_tab));
  const bool wants_input_strip = has_conversation || tab_probe.ink_visible;
  if (wants_input_strip) {
    const int native_w = WM_window_native_pixel_x(win);
    const int unit_w = (pad_ratio > 0.0f) ? int(float(native_w) * pad_ratio + 0.5f) : native_w;
    const int pad_real_w = (pad_ratio > 0.0f) ? native_w : 0;
    const int input_lines = agent_ui_composer_visual_lines(
        tab_probe.input_text, agent_ui_composer_wrap_width_px(unit_w, pad_real_w));
    const int strip_units = int(agent_ui_composer_strip_h(input_lines) + 0.5f);
    bottom_units = AGENT_TRANSCRIPT_GAP + strip_units + AGENT_INPUT_GAP + AGENT_CHIP_H +
                   AGENT_CARD_PAD_BOTTOM;
  }
  (void)win_logical_h;
  for (ARegion &other_ref : area->regionbase) {
    ARegion *other = &other_ref;
    int want = 0;
    if (other->regiontype == RGN_TYPE_HEADER) {
      want = header_logical;
    }
    else if (other->regiontype == RGN_TYPE_TOOLS) {
      int units;
      if (agent_tab_active) {
        /* The short "chips + foot" band is only right when the WINDOW region
         * actually hosts the whole-panel field. While the ink canvas is up it
         * does not (that field is not built, its chrome would cover the
         * canvas), so TOOLS must make room for the input strip — otherwise
         * the strip clamps to zero height inside a band with no space for it
         * and the island has no composer at all, which is how a landed
         * handwriting transcription ended up with nowhere to be seen. */
        units = wants_input_strip ? bottom_units : bottom_units_empty;
      }
      else {
        units = 4; /* Card foot only — the pane owns everything above. */
      }
      want = int(float(units) * u_logical + 0.5f);
    }
    if (want > 0 && other->sizey != want) {
      other->sizey = want;
      other->flag &= ~(RGN_FLAG_TOO_SMALL | RGN_FLAG_HIDDEN);
      ED_area_tag_region_size_update(area, other);
    }
  }
}

static void agent_bubble_composer_region_layout(const bContext *C, ARegion * /*region*/)
{
  agent_bubble_sync_chrome_sizes(C);
}

static void agent_bubble_composer_region_draw(const bContext *C, ARegion *region)
{
  /* The model chip re-records its rect below only when this draw paints it;
   * every other draw (pill, another tab, a failed begin) leaves the anchor
   * invalid, so an open model card closes on its next tick. */
  agent_model_card_anchor(CTX_wm_window(C), rctf{}, 0.0f, false);
  if (agent_bubble_window_is_pill(C)) {
    return;
  }
  agent_bubble_fill_region_backdrop(region);
  AgentIslandState state;
  AgentIslandLayout layout;
  if (!agent_bubble_island_begin(C, region, &state, &layout)) {
    return;
  }
  agent_ui_draw_island(region, &layout, &state);
  agent_bubble_island_end();
  if (agent_ui_tab_shows_chat(AgentTabId(state.active_tab))) {
    agent_bubble_island_controls_bottom(C, region, &layout, &state);

    if (state.ink_visible) {
      mixie_chat_draw_ink_strokes_for_region(C, region);
    }
  }
}

static void agent_bubble_references_region_draw(const bContext *C, ARegion *region)
{
  if (!agent_bubble_references_visible(C)) {
    return;
  }
  agent_bubble_fill_region_backdrop(region);
  AgentIslandState state;
  AgentIslandLayout layout;
  if (agent_bubble_island_begin(C, region, &state, &layout)) {
    agent_ui_draw_island(region, &layout, &state);
    agent_bubble_island_end();
    agent_bubble_references_draw(C, region, layout, state);
  }
}

static void agent_bubble_composer_region_init(wmWindowManager * /*wm*/, ARegion *region)
{
  ui::region_handlers_add(&region->runtime->handlers);
  mixie_chat_ink_footer_handler_register(region);
}

/** \} */

static int agent_bubble_height_floor_for_attachments(const int attachment_count)
{
  return AGENT_BUBBLE_DEFAULT_HEIGHT +
         ((attachment_count > 0) ? AGENT_BUBBLE_ATTACHMENT_HEIGHT_DELTA : 0);
}

#if defined(__APPLE__) || defined(_WIN32) || defined(__linux__)
static AgentBubbleSize bubble_fit_to_host(int width, int height)
{
  AgentBubbleSize host{};
  if (g_host_ghostwin) {
    Mixar_WindowGetContentSize(g_host_ghostwin, &host.width, &host.height);
  }
  return agent_bubble_fit_size({width, height}, host);
}

static void bubble_set_min_content_size(void *ghostwin, const int min_height)
{
  if (ghostwin == nullptr) {
    return;
  }
  /* The Scribble pad sets its own constraints (narrower than the island's
   * minimum width, taller than its maximum height); this per-frame sync must
   * not put the island's back while the pad is up. */
  if (g_bubble_pad_active && ghostwin == g_bubble_ghostwin) {
    return;
  }
  /* Skip the AppKit/Win32 calls when the constraints are already in
   * effect. This runs from the island's layout callback on every repaint —
   * a cross-runtime window call per frame for values that almost never
   * change.
   *
   * The cache MUST be invalidated whenever Mixar_WindowForceSize runs:
   * force-size clears both contentMinSize and contentMaxSize to allow
   * free resizing, so the limits need re-applying afterwards. Every
   * force-size on the bubble goes through bubble_force_size_and_refresh
   * below, which resets g_bubble_last_min_height to 0 (an impossible
   * height) before restoring the constraints. */
  if (min_height == g_bubble_last_min_height) {
    return;
  }
  g_bubble_last_min_height = min_height;
  const AgentBubbleSize minimum = bubble_fit_to_host(AGENT_BUBBLE_MIN_WIDTH, min_height);
  Mixar_WindowSetMinContentSize(ghostwin, minimum.width, minimum.height);
  /* Native screen bounds constrain resizing; the preset is not a maximum.
   * Only AppKit keeps a content maximum that has to be cleared — Win32's
   * default ptMaxTrackSize is already the monitor work area and the Mixar
   * overlay never narrows it, so there is no Windows counterpart to call. */
#ifdef __APPLE__
  Mixar_WindowSetMaxContentSize(ghostwin, 0, 0);
#endif
}

/* A resize the footer's draw/layout callback asked for, applied later by
 * agent_bubble_footer_region_listener. Draw and layout callbacks must never
 * resize the OS window or re-run ED_screen_refresh themselves: that pass has
 * the bubble's framebuffer bound and is iterating area->regionbase, so a
 * refresh from inside it re-enters region init for the region on the stack,
 * recomputes every winrct under a viewport still set from the old rects, and
 * resizes the GL window mid-present — the nvoglv64 access violations
 * wm_draw.cc documents for this window. */
static int g_bubble_pending_resize_height = 0;
static int g_bubble_pending_resize_floor = 0;

/**
 * Write a window's size through Blender's layout pass (wmWindow size, screen
 * verts, area init) so the next draw lays out at the new dimensions instead
 * of one event-loop iteration later. `C` may be null: the screen is then only
 * TAGGED (`do_refresh`) and the event loop runs ED_screen_refresh itself in
 * ED_screen_ensure_updated later in the same pass — the form the listener
 * uses, because a listener carries no context.
 *
 * `fallback_width`/`fallback_height` are LOGICAL points, like every
 * Mixar_Window* size — they stand in when the pixel query fails.
 */
static void bubble_write_window_size(bContext *C,
                                     wmWindowManager *wm,
                                     wmWindow *w,
                                     void *ghostwin,
                                     const int fallback_width,
                                     const int fallback_height)
{
  if (w == nullptr || ghostwin == nullptr) {
    return;
  }
  /* BACKING pixels (0 when the query fails). */
  int pixel_width = 0;
  int pixel_height = 0;
  Mixar_WindowGetContentPixelSize(ghostwin, &pixel_width, &pixel_height);

  {
    /* THE TWO SIZES LIVE IN DIFFERENT SPACES, and mixing them silently
     * doubles the bubble's layout on Retina:
     *   - wmWindow::sizex/sizey are LOGICAL POINTS. Blender derives the
     *     screen rect from them as sizex * GHOST_GetNativePixelSize()
     *     (see WM_window_native_pixel_x / WM_window_rect_calc).
     *   - ScrVert coordinates, and Mixar_WindowGetContentPixelSize, are
     *     BACKING PIXELS — the space ED_screen_refresh rescales the
     *     verts against.
     * Assigning the backing size straight into sizex left a 400pt (800px)
     * bubble claiming an 800pt window, so the area was laid out 1600px
     * wide inside an 800px one: the Send button and the header's
     * history/rules controls landed off-window and the composer field ran
     * past the right edge. Attaching an image was the usual trigger,
     * because that is what re-runs this force-size. */
    const int native_x = WM_window_native_pixel_x(w);
    const float fac = (w->sizex > 0 && native_x > 0) ? float(native_x) / float(w->sizex) : 1.0f;

    int logical_width = fallback_width;
    int logical_height = fallback_height;
    if (pixel_width > 0 && pixel_height > 0) {
      logical_width = int(float(pixel_width) / fac);
      logical_height = int(float(pixel_height) / fac);
    }
    const int backing_width = int(float(logical_width) * fac);
    const int backing_height = int(float(logical_height) * fac);

    w->sizex = logical_width;
    w->sizey = logical_height;
    bScreen *screen = WM_window_get_active_screen(w);
    if (screen == nullptr) {
      return;
    }
    ScrArea *area = screen->areabase.first_as<ScrArea>();
    if (area == nullptr) {
      return;
    }
    if (area->v1 != nullptr) {
      area->v1->vec.x = 0;
      area->v1->vec.y = 0;
    }
    if (area->v2 != nullptr) {
      area->v2->vec.x = 0;
      area->v2->vec.y = backing_height - 1;
    }
    if (area->v3 != nullptr) {
      area->v3->vec.x = backing_width - 1;
      area->v3->vec.y = backing_height - 1;
    }
    if (area->v4 != nullptr) {
      area->v4->vec.x = backing_width - 1;
      area->v4->vec.y = 0;
    }
    if (C != nullptr && wm != nullptr) {
      ED_screen_refresh(C, wm, w);
    }
    else {
      /* Deferred: ED_screen_ensure_updated picks this up before the next
       * draw, outside any region draw pass. */
      screen->do_refresh = true;
    }
    ED_area_tag_redraw(area);
  }
}

/* Force a new size onto the OS window, then write it through Blender. */
static void bubble_apply_window_size(
    bContext *C, wmWindowManager *wm, wmWindow *w, void *ghostwin, int width, int height)
{
  if (ghostwin == nullptr || w == nullptr) {
    return;
  }

  if (ghostwin == g_bubble_ghostwin && !g_bubble_pad_active) {
    const AgentBubbleSize fitted = bubble_fit_to_host(width, height);
    width = fitted.width;
    height = fitted.height;
  }
  Mixar_WindowForceSize(ghostwin, width, height);
  /* Force-size cleared the OS min/max constraints — invalidate the
   * cache so the next bubble_set_min_content_size re-applies them. */
  g_bubble_last_min_height = 0;
  bubble_set_min_content_size(ghostwin, AGENT_BUBBLE_MIN_HEIGHT);
  bubble_write_window_size(C, wm, w, ghostwin, width, height);
}

static void bubble_force_size_and_refresh(bContext *C, void *ghostwin, int width, int height)
{
  if (ghostwin == nullptr) {
    return;
  }
  wmWindowManager *wm = CTX_wm_manager(C);
  if (wm == nullptr) {
    return;
  }
  for (wmWindow &w_iter : wm->windows) {
    wmWindow *w = &w_iter;
    if (w->runtime->ghostwin == ghostwin) {
      bubble_apply_window_size(C, wm, w, ghostwin, width, height);
      break;
    }
  }
}

/**
 * The Scribble pad re-seats the island natively and then only needs Blender's
 * idea of the size brought back in line — no force-size, so the pad's own
 * OS constraints stay exactly as it set them.
 */
static void bubble_sync_wm_window_size(bContext *C,
                                       void *ghostwin,
                                       const int fallback_width,
                                       const int fallback_height)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  if (wm == nullptr) {
    return;
  }
  for (wmWindow &w_iter : wm->windows) {
    wmWindow *w = &w_iter;
    if (w->runtime->ghostwin == ghostwin) {
      bubble_write_window_size(C, wm, w, ghostwin, fallback_width, fallback_height);
      break;
    }
  }
}

/* Called from the footer draw/layout pass: record the wanted size and wake
 * the event loop; the listener applies it. */
static void agent_bubble_request_resize(const bContext *C, int target_height, int height_floor)
{
  g_bubble_pending_resize_height = target_height;
  g_bubble_pending_resize_floor = height_floor;
  /* Only appends to the WM notifier queue — safe from a draw callback. */
  WM_event_add_notifier(C, NC_SPACE | ND_SPACE_AGENT_BUBBLE, nullptr);
}
#endif

/* Region listener: apply a resize the draw/layout pass asked for. Runs from
 * wm_event_do_notifiers — nothing bound, no region draw on the stack —
 * and only tags the screen; the same pass then refreshes it. Registered on
 * the island's TOOLS region, which replaced the footer it was written for. */
static void agent_bubble_footer_region_listener(const wmRegionListenerParams *params)
{
  agent_bubble_glass_region_listener(params);
#if defined(__APPLE__) || defined(_WIN32) || defined(__linux__)
  if (g_bubble_pending_resize_height <= 0) {
    return;
  }
  wmWindow *win = params->window;
  if (win == nullptr || win->runtime->ghostwin == nullptr ||
      win->runtime->ghostwin != g_bubble_ghostwin)
  {
    return;
  }
  const int target_height = g_bubble_pending_resize_height;
  const int height_floor = g_bubble_pending_resize_floor;
  g_bubble_pending_resize_height = 0;
  g_bubble_pending_resize_floor = 0;
  if (g_bubble_minimised) {
    return;
  }
  /* The force-size takes logical units; wmWindow::sizex/sizey are physical on Windows. */
  int width = AGENT_BUBBLE_DEFAULT_WIDTH, height = 0;
  Mixar_WindowGetContentSize(win->runtime->ghostwin, &width, &height);
  bubble_apply_window_size(
      nullptr, nullptr, win, win->runtime->ghostwin, width, std::max(target_height, height));
  bubble_set_min_content_size(win->runtime->ghostwin, height_floor);
#else
  (void)params;
#endif
}

static int agent_bubble_pending_attachment_count(const bContext *C)
{
  Scene *scene = CTX_data_scene(C);
  if (scene == nullptr) {
    return 0;
  }

  PointerRNA scene_ptr = RNA_id_pointer_create(&scene->id);
  PropertyRNA *attachments_prop = RNA_struct_find_property(
      &scene_ptr, "mixie_chat_pending_attachments");
  if (attachments_prop == nullptr) {
    return 0;
  }
  /* Attached context folders and files show as chips in the same reference column. */
  PropertyRNA *folders_prop = RNA_struct_find_property(&scene_ptr, "mixie_context_folders");
  PropertyRNA *files_prop = RNA_struct_find_property(&scene_ptr, "mixie_context_files");
  return RNA_property_collection_length(&scene_ptr, attachments_prop) +
         (folders_prop ? RNA_property_collection_length(&scene_ptr, folders_prop) : 0) +
         (files_prop ? RNA_property_collection_length(&scene_ptr, files_prop) : 0);
}

static int agent_bubble_collapsed_height_for_current_attachments(const bContext *C)
{
  int height = agent_bubble_height_floor_for_attachments(agent_bubble_pending_attachment_count(C));
  /* Open and restore share this floor. Grow-once only fires once per
   * process, so without the transcript delta here a minimised chat
   * restored at the empty 190 px height and stayed there. */
  if (const Scene *scene = CTX_data_scene(C)) {
    PointerRNA scene_ptr = RNA_id_pointer_create(&const_cast<Scene *>(scene)->id);
    PropertyRNA *messages = RNA_struct_find_property(&scene_ptr, "mixie_chat_messages");
    if (messages && RNA_property_collection_length(&scene_ptr, messages) > 0) {
      height += AGENT_BUBBLE_TRANSCRIPT_HEIGHT;
    }
  }
  return height;
}




/* Resize the pill window AND keep Blender's wmWindow / area / region
 * dimensions in sync IMMEDIATELY (don't wait for the GHOST resize
 * event to arrive next frame).
 *
 * Why this matters: Mixar_WindowForceSize resizes the NSWindow at
 * the AppKit layer. Blender catches the resize via GHOST_kEventWindowSize
 * and updates wmWindow::sizex/sizey + recomputes area & region
 * winrct on the NEXT event-loop iteration. Until that happens, the
 * header region still has its OLD width — and the separator_spacer
 * sandwich in header.py centres content within the old width, not
 * the new one, so the user sees the icon+text horizontally
 * off-centre. By writing the new sizes onto the wmWindow and
 * calling ED_area_init right here, the header re-lays out at the
 * new dimensions in the very next draw. */
static void pill_set_size(bContext *C, int width, int height, float radius)
{
  if (g_pill_ghostwin == nullptr) {
    return;
  }
#if defined(__APPLE__) || defined(_WIN32)
  Mixar_WindowForceSize(g_pill_ghostwin, width, height);
  Mixar_WindowSetCornerRadius(g_pill_ghostwin, radius);
  /* Queue setup if this window has not reached the event-loop listener yet. */
  agent_bubble_glass_request(C, g_pill_ghostwin, true);
#else
  (void)width;
  (void)height;
  (void)radius;
#endif

  /* Walk the WM looking for the pill's wmWindow so we can push the
   * new dimensions through Blender's layout pass synchronously.
   *
   * IMPORTANT: NSWindow frames are in POINTS but Blender's
   * wmWindow.sizex/sizey + screen verts are in PIXELS (set from
   * convertRectToBacking under the hood). On Retina the scale is 2,
   * so writing the raw point values here gives Blender HALF the
   * actual width — the HEADER region's winrct then lands at the
   * wrong width and the separator_spacer sandwich centres content
   * against the wrong axis. Reading the actual backing-store size
   * via Mixar_WindowGetContentPixelSize matches what GHOST reports
   * to Blender on real resize events, regardless of monitor scale. */
  int pixel_width = width;
  int pixel_height = height;
#if defined(__APPLE__) || defined(_WIN32)
  Mixar_WindowGetContentPixelSize(g_pill_ghostwin, &pixel_width, &pixel_height);
  if (pixel_width <= 0 || pixel_height <= 0) {
    pixel_width = width;
    pixel_height = height;
  }
#endif

  wmWindowManager *wm = CTX_wm_manager(C);
  if (wm == nullptr) {
    return;
  }
  for (wmWindow &w_iter : wm->windows) {
    wmWindow *w = &w_iter;
    if (w->runtime->ghostwin != g_pill_ghostwin) {
      continue;
    }
    w->sizex = pixel_width;
    w->sizey = pixel_height;
    bScreen *screen = WM_window_get_active_screen(w);
    if (screen == nullptr) {
      break;
    }
    ScrArea *area = screen->areabase.first_as<ScrArea>();
    if (area == nullptr) {
      break;
    }
    /* Push the new dimensions through to the screen layout AND
     * the area's totrct.
     *
     * area->totrct.xmax comes from area->v4->vec.x — a screen
     * vertex set during screen layout. Just calling ED_area_init
     * isn't enough: it reads totrct from existing verts, and
     * those verts still hold the OLD width. So the header lays
     * out at the OLD width and content centres against that —
     * looking visibly off-centre against the freshly-resized
     * NSWindow (the user's "not centered when minimised"
     * report).
     *
     * Update the four screen verts directly to span (0,0) to
     * (width-1, height-1), then call ED_screen_refresh which
     * recomputes every area's totrct + every region's winrct
     * from those verts. Match the order Blender uses internally:
     *   v1 = bottom-left, v2 = top-left, v3 = top-right, v4 = bottom-right.
     * Update HEADER region->sizey at the same time so our
     * area.cc overlay patch knows to use the full pill height.
     */
    /* Verts are in PIXEL space (matching wmWindow.sizex/sizey). */
    if (area->v1 != nullptr) {
      area->v1->vec.x = 0;
      area->v1->vec.y = 0;
    }
    if (area->v2 != nullptr) {
      area->v2->vec.x = 0;
      area->v2->vec.y = pixel_height - 1;
    }
    if (area->v3 != nullptr) {
      area->v3->vec.x = pixel_width - 1;
      area->v3->vec.y = pixel_height - 1;
    }
    if (area->v4 != nullptr) {
      area->v4->vec.x = pixel_width - 1;
      area->v4->vec.y = 0;
    }
    /* region->sizey is in unscaled units (Blender multiplies by
     * UI_SCALE_FAC internally) — pass the point value here, not
     * the pixel value. */
    for (ARegion &region_iter : area->regionbase) {
      ARegion *region = &region_iter;
      if (region->regiontype == RGN_TYPE_HEADER) {
        region->sizey = height;
        break;
      }
    }
    ED_screen_refresh(C, wm, w);
    ED_area_tag_redraw(area);
    break;
  }
}

/* Margin (px) between the pill's bottom and the screen's visible
 * frame bottom when the bubble is minimised and the pill snaps to
 * the centre-bottom of the screen. */
/* Resting pill floats well clear of the host's bottom edge (Higgsfield sits
 * its pill above the timeline, not glued to the frame). */
#define AGENT_BUBBLE_PILL_BOTTOM_MARGIN 72

/* Bottom margin used when snapping the FULL bubble window to the
 * centre-bottom of the screen at first open (and on subsequent
 * shows). Larger than the pill margin because the bubble is taller
 * — we want a similar visual gap from the screen's bottom edge in
 * both states, not a margin measured to the window's bottom edge. */
#define AGENT_BUBBLE_BOTTOM_MARGIN 60

/* Floating status pill (child window) dimensions. Small chip that
 * sits just above the bubble's top-left and tracks its position via
 * the macOS child-window relationship (see Mixar_WindowSetParent).
 *
 * The pill is its own AGENT_BUBBLE editor window, but with the
 * WINDOW (body) and TOOLS (footer) regions hidden so only the
 * HEADER region renders. The header drawer (header.py) detects
 * "I'm in a pill window" by the small width and renders just the
 * status pill, no drag handle. The pill window itself is set
 * borderless (see Mixar_WindowSetBorderless) so its content view
 * fills the entire frame with no chrome — eliminates the "two
 * background colours" issue that titled+transparent caused on the
 * small pill window.
 *
 * 80 wide × 26 tall fits "● Idle" / "● Running" snugly. The corner
 * radius is set to 13 (half the height) to give a true pill shape
 * with fully rounded ends rather than a small rounded rectangle. */
/* 110 wide accommodates "● Running" without clipping (80 was too
 * tight — "Idle" fit but "Running" overflowed). 28 tall gives the
 * dot icon a few extra pixels of breathing room; corner radius is
 * exactly half the height so left + right ends are fully rounded
 * (true pill shape, not a small rounded rectangle). */
/* Pill has TWO sizes that swap based on bubble state:
 *
 *   * SMALL (110×28, radius 14) — when the bubble is OPEN. The pill
 *     is a child window above the bubble's top-left and only shows
 *     the live status; it should be a quiet status indicator, not
 *     compete with the chat for attention.
 *   * LARGE (304×44, radius 22) — when the bubble is MINIMISED. The
 *     pill is the only thing the user sees, anchored at the host's
 *     centre-bottom; it doubles as the click target to restore the
 *     bubble, so it needs a readable preview without becoming a bar.
 *
 * The pill is created at SMALL size on first open, then resized
 * via Mixar_WindowForceSize + Mixar_WindowSetCornerRadius on every
 * minimise / restore transition (including the start_minimised
 * branch of the open op). */
/* The artboard's status pill: 135 x 38 units at the 1.5x export factor. */
#define AGENT_BUBBLE_PILL_WIDTH 90
#define AGENT_BUBBLE_PILL_HEIGHT 25
#define AGENT_BUBBLE_PILL_CORNER_RADIUS 14.0f

/* Christmas theme: the compact pill wears a Santa hat that pokes above the
 * capsule. The window grows UPWARD by the hat's headroom (its bottom edge,
 * where the pill seats above the island, does not move) and its OS shape is
 * the capsule plus the hat outline, so nothing but the drawing is frosted or
 * clickable (agent_ui_christmas_hat.cc). -1: unknown, re-apply on the next
 * tick (a repaired or freshly found window). */
static_assert(AGENT_BUBBLE_PILL_WIDTH == AGENT_XMAS_PILL_W);
static_assert(AGENT_BUBBLE_PILL_HEIGHT == AGENT_XMAS_PILL_CAPSULE_H);
static int g_pill_hat_state = -1;

[[maybe_unused]] static int pill_compact_height(const bool hat)
{
  return AGENT_BUBBLE_PILL_HEIGHT + (hat ? AGENT_XMAS_PILL_HEADROOM : 0);
}

/* The hat hangs off the capsule's top-left corner, so the window also grows
 * LEFT by the side margin; the capsule keeps its seat because the window is
 * placed that much further left (pill_compact_offset_x). */
[[maybe_unused]] static int pill_compact_width(const bool hat)
{
  return AGENT_BUBBLE_PILL_WIDTH + (hat ? AGENT_XMAS_PILL_SIDE : 0);
}
[[maybe_unused]] static int pill_compact_offset_x(const bool hat)
{
  return hat ? -AGENT_XMAS_PILL_SIDE : 0;
}

#if defined(__APPLE__) || defined(_WIN32)
/* The compact capsule's OS shape, with or without the hat. Plain corner
 * radius first: it is also what clears a previous ornament. */
static void pill_compact_shape_apply(void *ghostwin, const bool hat)
{
  Mixar_WindowSetCornerRadius(ghostwin, AGENT_BUBBLE_PILL_CORNER_RADIUS);
  if (hat) {
    float xy[AGENT_XMAS_HAT_MAX_POINTS][2];
    int counts[AGENT_XMAS_HAT_POLYGONS];
    const int polygons = agent_ui_christmas_hat_polygons(xy, counts);
    Mixar_WindowSetCapsuleOrnament(ghostwin,
                                   AGENT_BUBBLE_PILL_CORNER_RADIUS,
                                   float(AGENT_XMAS_PILL_HEADROOM),
                                   float(AGENT_XMAS_PILL_SIDE),
                                   0.0f,
                                   &xy[0][0],
                                   counts,
                                   polygons);
  }
  g_pill_hat_state = hat ? 1 : 0;
}
#endif

/* Elongated resting pill: last-prompt preview + Mixie the cat on its chip.
 * Compact cut of the 643x85 export; aspect stays above 4 so the elongated
 * painter runs. Radius is half the height — a true capsule. */
#define AGENT_BUBBLE_PILL_WIDTH_LARGE 304
#define AGENT_BUBBLE_PILL_HEIGHT_LARGE 44
#define AGENT_BUBBLE_PILL_CORNER_RADIUS_LARGE 22.0f

/* While viewport Sketch is armed the resting pill is where typing lands, so it
 * grows a little and carries a Voice button and a blinking caret
 * (agent_ui_pill_draft.cc). Aspect stays above 4 for the elongated painter. */
#define AGENT_BUBBLE_PILL_WIDTH_SKETCH 352
#define AGENT_BUBBLE_PILL_HEIGHT_SKETCH 52
#define AGENT_BUBBLE_PILL_CORNER_RADIUS_SKETCH 26.0f

/* The resting pill currently wears the Sketch size. Seats and the user's
 * remembered offset are stored for the default LARGE pill; the helpers below
 * convert, keeping the pill's bottom-centre wherever it was seated. */
static bool g_pill_rest_sketch = false;
/* Christmas: the resting pill wears the Santa hat on its top-right. Like the
 * compact pill's, the window grows UPWARD by the hat's headroom (the capsule's
 * bottom edge keeps its seat) and its OS shape is capsule plus hat. Only where
 * the OS shape can carry the hat (macOS, Windows). */
static bool g_pill_rest_hat = false;
[[maybe_unused]] static int pill_rest_width()
{
  return g_pill_rest_sketch ? AGENT_BUBBLE_PILL_WIDTH_SKETCH : AGENT_BUBBLE_PILL_WIDTH_LARGE;
}
/** The capsule alone, without the hat's headroom. */
[[maybe_unused]] static int pill_rest_capsule_height()
{
  return g_pill_rest_sketch ? AGENT_BUBBLE_PILL_HEIGHT_SKETCH : AGENT_BUBBLE_PILL_HEIGHT_LARGE;
}
[[maybe_unused]] static int pill_rest_headroom()
{
  return g_pill_rest_hat ? agent_ui_christmas_rest_headroom(pill_rest_capsule_height()) : 0;
}
/** The window: capsule plus the hat's headroom while it is worn. */
[[maybe_unused]] static int pill_rest_height()
{
  return pill_rest_capsule_height() + pill_rest_headroom();
}
/** The hat hangs off the capsule's top-right corner: the window is wider by
 * this on the RIGHT. Seats are computed for the capsule (pill_rest_width), so
 * its left edge, and with it the capsule, stays where it was. */
[[maybe_unused]] static int pill_rest_side()
{
  return g_pill_rest_hat ? agent_ui_christmas_rest_side(pill_rest_capsule_height()) : 0;
}
/** The window: capsule plus the hat's side margin while it is worn. */
[[maybe_unused]] static int pill_rest_window_width()
{
  return pill_rest_width() + pill_rest_side();
}
[[maybe_unused]] static float pill_rest_radius()
{
  return g_pill_rest_sketch ? AGENT_BUBBLE_PILL_CORNER_RADIUS_SKETCH :
                              AGENT_BUBBLE_PILL_CORNER_RADIUS_LARGE;
}
/** Top-left shift of the current resting pill from a LARGE one on the same seat. */
[[maybe_unused]] static int pill_rest_dx()
{
  return (AGENT_BUBBLE_PILL_WIDTH_LARGE - pill_rest_width()) / 2;
}
[[maybe_unused]] static int pill_rest_dy()
{
  return AGENT_BUBBLE_PILL_HEIGHT_LARGE - pill_rest_height();
}
/** Viewport Sketch is armed (`wm.mixar_mark_armed`); absent reads as off. */
[[maybe_unused]] static bool pill_sketch_wanted(wmWindowManager *wm)
{
  if (wm == nullptr) {
    return false;
  }
  PointerRNA wm_ptr = RNA_id_pointer_create(&wm->id);
  PropertyRNA *prop = RNA_struct_find_property(&wm_ptr, "mixar_mark_armed");
  return prop && RNA_property_type(prop) == PROP_BOOLEAN &&
         RNA_property_boolean_get(&wm_ptr, prop);
}

/** The resting pill's wanted Sketch and hat state; true when either changed. */
[[maybe_unused]] static bool pill_rest_mode_refresh(wmWindowManager *wm)
{
  const bool sketch = pill_sketch_wanted(wm);
#if defined(__APPLE__) || defined(_WIN32)
  const bool hat = agent_ui_christmas_enabled(wm);
#else
  const bool hat = false;
#endif
  const bool changed = sketch != g_pill_rest_sketch || hat != g_pill_rest_hat;
  g_pill_rest_sketch = sketch;
  g_pill_rest_hat = hat;
  return changed;
}

/* The resting capsule's OS shape: plain corner radius (which also clears a
 * previous ornament), plus the hat mirrored onto its top-right while worn. */
[[maybe_unused]] static void pill_rest_shape_apply(void *ghostwin)
{
#if defined(__APPLE__) || defined(_WIN32)
  if (ghostwin == nullptr) {
    return;
  }
  Mixar_WindowSetCornerRadius(ghostwin, pill_rest_radius());
  if (g_pill_rest_hat) {
    const int headroom = pill_rest_headroom();
    float xy[AGENT_XMAS_HAT_MAX_POINTS][2];
    int counts[AGENT_XMAS_HAT_POLYGONS];
    const int polygons = agent_ui_christmas_hat_polygons(xy,
                                                         counts,
                                                         float(headroom) /
                                                             float(AGENT_XMAS_PILL_HEADROOM),
                                                         float(pill_rest_window_width()));
    Mixar_WindowSetCapsuleOrnament(ghostwin,
                                   pill_rest_radius(),
                                   float(headroom),
                                   0.0f,
                                   float(pill_rest_side()),
                                   &xy[0][0],
                                   counts,
                                   polygons);
  }
#else
  (void)ghostwin;
#endif
}

/* Duration (seconds) of the minimise glide animation — pill slides
 * + grows from above-bubble to centre-bottom while the bubble
 * fades out. ~0.28 s is the upper end of "responsive" UI motion;
 * shorter feels jumpy, longer feels sluggish. */
/* Ease-out-quint float in/out: quick to ~90%%, soft settle. Expand slightly
 * longer than collapse — an entrance can savour its settle, an exit should
 * get out of the way. */
#define AGENT_BUBBLE_MINIMISE_ANIM_DURATION 0.20f
#define AGENT_BUBBLE_EXPAND_ANIM_DURATION 0.26f
#define AGENT_BUBBLE_FLOAT_RISE_PT 18
/* Gap (px) between the bottom of the pill and the top of the
 * bubble — small visual separation matching the Figma where the
 * pill floats slightly above the main bubble. */
#define AGENT_BUBBLE_PILL_GAP 6

#if defined(__APPLE__) || defined(_WIN32)
/**
 * Seat the MINIMISED pill on the host and keep it there across host moves
 * and resizes: at the seat the user gave it by dragging (an offset anchor),
 * else at the design's centre-bottom. The one place the resting seat is
 * decided — a re-minimise that anchored centre-bottom directly used to snap
 * a pill the user had moved straight back to the default. Falls back to the
 * screen when no host window is known (opened from an unusual context).
 */
/* Cinema Mode dock seat. While the Cinema surface draws, the resting pill
 * is the design's chat bar under the camera gate: the View3D overlay hands
 * over the seat's bottom y in the host's WINDOW PIXELS (the only coordinate
 * it has) and the pill is anchored centre-bottom with that margin. The
 * margin is measured from the host's CONTENT bottom, which is why this goes
 * through the centre-bottom anchor and not the offset one: parent offsets
 * are measured from the FRAME top (see the pad's insets), and converting a
 * content-relative y to a frame offset needs the title bar height, which
 * no helper reports. It outranks the user-placed seat only while it is
 * valid; leaving Cinema Mode restores whatever seat rule applied before.
 * Cleared with the window pointers on close. */
static bool g_pill_cinema_seat_valid = false;
static void *g_pill_cinema_host = nullptr;
static int g_pill_cinema_bottom_px = 0;

static float host_pixels_per_point(void *host)
{
  int lw = 0, lh = 0, pw = 0, ph = 0;
  if (host == nullptr || !Mixar_WindowGetContentSize(host, &lw, &lh) || lw <= 0) {
    return 0.0f;
  }
  Mixar_WindowGetContentPixelSize(host, &pw, &ph);
  return pw > 0 ? float(pw) / float(lw) : 0.0f;
}

static bool pill_cinema_margin(int *r_margin_bottom)
{
  if (!g_pill_cinema_seat_valid || g_host_ghostwin == nullptr ||
      g_pill_cinema_host != g_host_ghostwin)
  {
    return false;
  }
  const float scale = host_pixels_per_point(g_host_ghostwin);
  if (scale <= 0.0f) {
    return false;
  }
  *r_margin_bottom = int(roundf(float(g_pill_cinema_bottom_px) / scale));
  return true;
}

static void pill_seat_on_host()
{
  if (g_pill_ghostwin == nullptr) {
    return;
  }
  if (g_host_ghostwin == nullptr) {
    Mixar_WindowSnapToCentreBottom(g_pill_ghostwin, AGENT_BUBBLE_PILL_BOTTOM_MARGIN);
    return;
  }
  int cinema_margin = 0;
  if (pill_cinema_margin(&cinema_margin)) {
    Mixar_WindowAnchorAtParentCentreBottom(g_pill_ghostwin, g_host_ghostwin, cinema_margin);
    return;
  }
  if (g_pill_user_placed) {
    Mixar_WindowAnchorAtParentOffset(g_pill_ghostwin,
                                     g_host_ghostwin,
                                     g_pill_user_offset_x + pill_rest_dx(),
                                     g_pill_user_offset_y + pill_rest_dy());
    return;
  }
  if (g_bubble_seat_valid) {
    Mixar_WindowAnchorAtParentOffset(
        g_pill_ghostwin, g_host_ghostwin,
        g_bubble_seat_x + (g_bubble_seat_width - pill_rest_width()) / 2,
        g_bubble_seat_y + g_bubble_seat_height - pill_rest_height());
    return;
  }
  Mixar_WindowAnchorAtParentCentreBottom(
      g_pill_ghostwin, g_host_ghostwin, AGENT_BUBBLE_PILL_BOTTOM_MARGIN);
}

/**
 * Record where the user-placed pill currently sits relative to the host, so
 * the next minimise seats it there again. Called when the pill LEAVES its
 * resting seat (restore) and when a drag ends on the platform that reports
 * one (Win32; an AppKit window-server drag ends silently, so the restore
 * read is what remembers a macOS drag). No-op until the user has dragged
 * the pill — the default centre-bottom seat must keep re-centring on host
 * resizes, which a captured fixed offset would not.
 */
void ED_agent_bubble_set_cinema_seat(const wmWindow *host, const bool valid, const int bottom_y_px)
{
  void *ghost = (host != nullptr && host->runtime != nullptr) ? host->runtime->ghostwin : nullptr;
  const bool changed = (valid != g_pill_cinema_seat_valid) ||
                       (valid && (ghost != g_pill_cinema_host || bottom_y_px != g_pill_cinema_bottom_px));
  if (!changed) {
    return;
  }
  g_pill_cinema_seat_valid = valid && ghost != nullptr;
  g_pill_cinema_host = g_pill_cinema_seat_valid ? ghost : nullptr;
  g_pill_cinema_bottom_px = bottom_y_px;
  /* A pill already resting moves to (or back from) the dock seat at once. */
  if (g_bubble_minimised && g_pill_ghostwin != nullptr && g_host_ghostwin != nullptr) {
    pill_seat_on_host();
  }
}

int ED_agent_bubble_pill_band_px(const wmWindow *host)
{
  void *ghost = (host != nullptr && host->runtime != nullptr) ? host->runtime->ghostwin : nullptr;
  const float scale = host_pixels_per_point(ghost);
  return scale > 0.0f ? int(roundf(pill_rest_capsule_height() * scale)) : 0;
}

static void pill_remember_user_seat()
{
  if (!g_pill_user_placed || g_pill_ghostwin == nullptr || g_host_ghostwin == nullptr) {
    return;
  }
  int ox = 0;
  int oy = 0;
  if (Mixar_WindowGetParentOffset(g_pill_ghostwin, g_host_ghostwin, &ox, &oy)) {
    /* Stored for the LARGE pill, whatever size is resting there now. */
    g_pill_user_offset_x = ox - pill_rest_dx();
    g_pill_user_offset_y = oy - pill_rest_dy();
  }
}

static void bubble_restore_seat(int width, int height)
{
  if (!g_host_ghostwin || !g_bubble_ghostwin) {
    return;
  }
  if (g_pill_user_placed) {
    pill_remember_user_seat();
    Mixar_WindowAnchorAtParentOffset(
        g_bubble_ghostwin, g_host_ghostwin,
        g_pill_user_offset_x + (AGENT_BUBBLE_PILL_WIDTH_LARGE - width) / 2,
        g_pill_user_offset_y + AGENT_BUBBLE_PILL_HEIGHT_LARGE - height);
  }
  else if (g_bubble_seat_valid) {
    Mixar_WindowAnchorAtParentOffset(
        g_bubble_ghostwin, g_host_ghostwin,
        g_bubble_seat_x + (g_bubble_seat_width - width) / 2,
        g_bubble_seat_y + g_bubble_seat_height - height);
  }
  else {
    Mixar_WindowSnapToCentreBottomOfWindow(
        g_bubble_ghostwin, g_host_ghostwin, AGENT_BUBBLE_BOTTOM_MARGIN);
  }
}

/* Scribble pad frame, in logical px. The pad takes the host's right third,
 * from under the topbar to above the status bar, a small gap off the right
 * edge. Narrower hosts clamp the pad to what the layout will still draw. */
#define AGENT_BUBBLE_PAD_MIN_WIDTH 616
#define AGENT_BUBBLE_PAD_MIN_HEIGHT 420
#define AGENT_BUBBLE_PAD_TOP_INSET 56
/* Measured from the host's FRAME top but sized from its CONTENT height, so
 * the effective bottom gap is this plus the host's title bar. */
#define AGENT_BUBBLE_PAD_BOTTOM_INSET 16
#define AGENT_BUBBLE_PAD_SIDE_INSET 12

/** Keep the island following the host from wherever it now sits. */
static void bubble_rebaseline_host_tracking()
{
  if (g_bubble_ghostwin == nullptr || g_host_ghostwin == nullptr) {
    return;
  }
#ifdef _WIN32
  Mixar_WindowSetParentTracked(g_bubble_ghostwin, g_host_ghostwin);
#else
  Mixar_WindowSetParentPlain(g_bubble_ghostwin, g_host_ghostwin);
#endif
}

/**
 * Re-seat the open island as the Scribble PAD: the host's right third, tall,
 * on the Agent tab. Saves the frame it leaves so the disarm can put it back.
 * No-op while minimised (the pill is not in the viewport's way) or without a
 * host window to measure against.
 */
static void agent_bubble_pad_apply(bContext *C)
{
  if (g_bubble_pad_active || g_bubble_ghostwin == nullptr || g_bubble_minimised ||
      g_host_ghostwin == nullptr)
  {
    return;
  }
  int host_w = 0;
  int host_h = 0;
  if (!Mixar_WindowGetContentSize(g_host_ghostwin, &host_w, &host_h) || host_w <= 0 ||
      host_h <= 0)
  {
    return;
  }

  /* Remember where the island was, relative to the host. */
  int cur_w = 0;
  int cur_h = 0;
  g_pad_saved_valid = Mixar_WindowGetContentSize(g_bubble_ghostwin, &cur_w, &cur_h) &&
                      cur_w > 0 && cur_h > 0 &&
                      Mixar_WindowGetParentOffset(
                          g_bubble_ghostwin, g_host_ghostwin, &g_pad_saved_off_x, &g_pad_saved_off_y);
  g_pad_saved_w = cur_w;
  g_pad_saved_h = cur_h;

  int pad_w = std::max(host_w / 3, AGENT_BUBBLE_PAD_MIN_WIDTH);
  pad_w = std::min(pad_w, std::max(host_w - AGENT_BUBBLE_PAD_SIDE_INSET * 2, 1));
  int pad_h = host_h - AGENT_BUBBLE_PAD_TOP_INSET - AGENT_BUBBLE_PAD_BOTTOM_INSET;
  pad_h = std::max(pad_h, std::min(AGENT_BUBBLE_PAD_MIN_HEIGHT, host_h));
  const int off_x = host_w - pad_w - AGENT_BUBBLE_PAD_SIDE_INSET;
  const int off_y = AGENT_BUBBLE_PAD_TOP_INSET;

  /* Flag first: the per-frame constraint sync stands down on it. */
  g_bubble_pad_active = true;

  /* The pad has no tab strip, so the card must be showing the chat. A chat
   * tab already showing it (Agent, Add-on) is kept — forcing Agent here would
   * leave the Add-on tab's scene mode without its tab. */
  if (wmWindowManager *wm = CTX_wm_manager(C)) {
    PointerRNA wm_ptr = RNA_id_pointer_create(&wm->id);
    if (RNA_struct_find_property(&wm_ptr, "mixar_bubble_tab") &&
        !ED_agent_bubble_tab_shows_chat(C, true))
    {
      RNA_enum_set_identifier(C, &wm_ptr, "mixar_bubble_tab", "AGENT");
    }
  }

  /* Constraints both sides of the resize: Win32 enforces the minimum size
   * inside SetWindowPos (so the pad's must be in place BEFORE), while the
   * Cocoa force-size resets min/max to permissive values (so they go back
   * AFTER). */
  Mixar_WindowSetMinContentSize(
      g_bubble_ghostwin, AGENT_BUBBLE_PAD_MIN_WIDTH, AGENT_BUBBLE_PAD_MIN_HEIGHT);
  Mixar_WindowForceSize(g_bubble_ghostwin, pad_w, pad_h);
  g_bubble_last_min_height = 0;
  Mixar_WindowSetMinContentSize(
      g_bubble_ghostwin, AGENT_BUBBLE_PAD_MIN_WIDTH, AGENT_BUBBLE_PAD_MIN_HEIGHT);
#ifdef __APPLE__
  Mixar_WindowSetMaxContentSize(g_bubble_ghostwin, 0, 0);
#endif
  bubble_sync_wm_window_size(C, g_bubble_ghostwin, pad_w, pad_h);
  Mixar_WindowPlaceInParent(g_bubble_ghostwin, g_host_ghostwin, off_x, off_y);
  bubble_rebaseline_host_tracking();
}

/**
 * Put the island back where it was before the pad. Safe to call when the pad
 * is not up; a pad that was minimised meanwhile only drops the flag — the
 * restore path sizes and seats the island itself.
 */
static void agent_bubble_pad_restore(bContext *C)
{
  if (!g_bubble_pad_active) {
    return;
  }
  g_bubble_pad_active = false;
  if (g_bubble_ghostwin == nullptr || g_bubble_minimised) {
    return;
  }
  const int collapsed = agent_bubble_collapsed_height_for_current_attachments(C);
  const int w = g_pad_saved_valid ? g_pad_saved_w : AGENT_BUBBLE_DEFAULT_WIDTH;
  const int h = g_pad_saved_valid ? std::max(g_pad_saved_h, collapsed) : collapsed;
  /* Re-applies the island's own min/max as it goes. */
  bubble_force_size_and_refresh(C, g_bubble_ghostwin, w, h);
  bubble_set_min_content_size(g_bubble_ghostwin, collapsed);
  if (g_host_ghostwin != nullptr) {
    if (g_pad_saved_valid) {
      Mixar_WindowPlaceInParent(
          g_bubble_ghostwin, g_host_ghostwin, g_pad_saved_off_x, g_pad_saved_off_y);
    }
    else {
      Mixar_WindowSnapToCentreBottomOfWindow(
          g_bubble_ghostwin, g_host_ghostwin, AGENT_BUBBLE_BOTTOM_MARGIN);
    }
    bubble_rebaseline_host_tracking();
  }
}

/* Saved .mixar files can restore the agent bubble's wmWindow instances
 * before this operator runs. Those windows did not pass through the
 * live create path, so their OS window styles can come back as regular
 * titled windows with min/max/close controls. Re-apply the native bubble
 * policy to any restored SPACE_AGENT_BUBBLE windows before deciding
 * whether a new bubble needs to be opened. */
static bool agent_bubble_repair_existing_windows(bContext *C)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  if (wm == nullptr) {
    return false;
  }

  bool found_bubble = false;
  void *repaired_bubble = nullptr;
  void *repaired_pill = nullptr;

  for (wmWindow &win_iter : wm->windows) {
    wmWindow *win = &win_iter;
    if (win->runtime->ghostwin == nullptr) {
      continue;
    }

    bScreen *screen = WM_window_get_active_screen(win);
    if (screen == nullptr || !BLI_listbase_is_single(&screen->areabase)) {
      continue;
    }

    ScrArea *area = screen->areabase.first_as<ScrArea>();
    if (area == nullptr || area->spacetype != SPACE_AGENT_BUBBLE) {
      continue;
    }

    bool has_body_or_footer = false;
    for (ARegion &region_iter : area->regionbase) {
      ARegion *region = &region_iter;
      if (ELEM(region->regiontype, RGN_TYPE_WINDOW, RGN_TYPE_TOOLS)) {
        has_body_or_footer = true;
        break;
      }
    }

    if (has_body_or_footer) {
#ifdef __APPLE__
      Mixar_WindowMarkAsFloatingDock(win->runtime->ghostwin);
#endif
      Mixar_WindowSetChromeless(win->runtime->ghostwin, true);
      Mixar_WindowSetFloatingLevel(win->runtime->ghostwin);
      Mixar_WindowSetHidesOnDeactivate(win->runtime->ghostwin, true);
      Mixar_WindowSetCornerRadius(win->runtime->ghostwin, AGENT_BUBBLE_CORNER_RADIUS);
      agent_bubble_glass_reset(win->runtime->ghostwin);
      agent_bubble_glass_request(C, win->runtime->ghostwin, false);
      const int collapsed_height = agent_bubble_collapsed_height_for_current_attachments(C);
      bubble_force_size_and_refresh(
          C, win->runtime->ghostwin, AGENT_BUBBLE_DEFAULT_WIDTH, collapsed_height);
      bubble_set_min_content_size(win->runtime->ghostwin, collapsed_height);
#ifdef _WIN32
      if (g_host_ghostwin != nullptr) {
        Mixar_WindowSetParentTracked(win->runtime->ghostwin, g_host_ghostwin);
      }
#endif
#ifdef __APPLE__
      if (g_host_ghostwin != nullptr) {
        Mixar_WindowSetParentPlain(win->runtime->ghostwin, g_host_ghostwin);
      }
      Mixar_WindowOrderFront(win->runtime->ghostwin);
      wm_glass_placement_changed();
#endif
      /* Snap the bubble back to the host's centre-bottom so the
       * "Open Agent" button always brings it to a predictable location
       * — even if the user previously dragged it off-screen or onto
       * another monitor. Mirrors the first-open and restore paths. */
      if (g_host_ghostwin != nullptr) {
        Mixar_WindowSnapToCentreBottomOfWindow(win->runtime->ghostwin,
                                               g_host_ghostwin,
                                               AGENT_BUBBLE_BOTTOM_MARGIN);
      }
      g_bubble_ghostwin = win->runtime->ghostwin;
      g_bubble_minimised = false;
      repaired_bubble = win->runtime->ghostwin;
      found_bubble = true;
    }
    else {
#ifdef __APPLE__
      Mixar_WindowMarkAsFloatingDock(win->runtime->ghostwin);
#endif
      Mixar_WindowSetBorderless(win->runtime->ghostwin);
      agent_bubble_glass_reset(win->runtime->ghostwin);
      agent_bubble_glass_request(C, win->runtime->ghostwin, true);
      Mixar_WindowSetFloatingLevel(win->runtime->ghostwin);
      Mixar_WindowSetHidesOnDeactivate(win->runtime->ghostwin, true);
      Mixar_WindowSetCornerRadius(win->runtime->ghostwin, AGENT_BUBBLE_PILL_CORNER_RADIUS);
      Mixar_WindowSetMinContentSize(win->runtime->ghostwin, 40, 20);
      g_pill_ghostwin = win->runtime->ghostwin;
      /* Size and hat are re-applied by the island tick. */
      g_pill_hat_state = -1;
      g_pill_rest_hat = false;
      repaired_pill = win->runtime->ghostwin;
    }
  }

  if (repaired_bubble != nullptr && repaired_pill != nullptr) {
    Mixar_WindowSetParent(repaired_pill, repaired_bubble);
    Mixar_WindowPositionAboveParent(repaired_pill,
                                    repaired_bubble,
                                    /*offset_x=*/0,
                                    /*offset_y=*/AGENT_BUBBLE_PILL_GAP);
  }

  return found_bubble;
}
#else /* !(defined(__APPLE__) || defined(_WIN32)) */

/* No native window anchoring on this platform, so the resting pill is
 * unreachable (the minimise/restore operators are compiled out) and there is
 * no pill to seat under the Cinema gate: the seat is a no-op and the band it
 * would occupy is zero. Both functions are declared unconditionally in
 * ED_space_api.hh and called unconditionally by the cross-platform Cinema
 * gate, so they need a definition on every platform or the link fails. */
void ED_agent_bubble_set_cinema_seat(const wmWindow * /*host*/,
                                     bool /*valid*/,
                                     int /*bottom_y_px*/)
{
}

int ED_agent_bubble_pill_band_px(const wmWindow * /*host*/)
{
  return 0;
}
#endif

static bool agent_bubble_window_contains_space(const wmWindow *win)
{
  if (win == nullptr) {
    return false;
  }

  bScreen *screen = WM_window_get_active_screen(win);
  if (screen == nullptr) {
    return false;
  }

  for (ScrArea &area_iter : screen->areabase) {
    ScrArea *area = &area_iter;
    if (area->spacetype == SPACE_AGENT_BUBBLE) {
      return true;
    }
  }
  return false;
}

wmWindow *ED_agent_bubble_host_window_get(wmWindowManager *wm)
{
  if (wm == nullptr || g_host_ghostwin == nullptr) {
    return nullptr;
  }
  for (wmWindow &win : wm->windows) {
    if (win.runtime->ghostwin == g_host_ghostwin) {
      return &win;
    }
  }
  return nullptr;
}

/**
 * Reset the cached bubble/pill ghost-window pointers and minimise/expand
 * flags. Every consumer (bubble_force_size_and_refresh, pill_set_size, the
 * minimise/restore/expand ops) gates purely on `!= nullptr` and then
 * dereferences the underlying GHOST_WindowWin32 object, so once a bubble/
 * pill wmWindow is destroyed, leaving these set is a use-after-free the
 * next time one of those consumers runs.
 *
 * `wm_window_close()` (wm_window.cc) calls this itself whenever it
 * destroys a window hosting an Agent Bubble space, which is the single
 * choke point every close path funnels through (quit, pre-read purge, this
 * operator, plain `bpy.ops.wm.window_close()`, and the recursive
 * child-window close for the pill) — so callers don't need to call this
 * directly. #agent_bubble_close_all_windows below still calls it explicitly
 * too, as a belt-and-suspenders reset for stale flags when there was no
 * live window left to close.
 */
void ED_agent_bubble_windows_closed()
{
  agent_bubble_glass_reset();
  agent_ui_cat_scheduler_forget();
  agent_ui_christmas_snow_forget();
  g_pill_hat_state = -1;
  ++g_bubble_motion_generation;
  g_bubble_minimise_pending = false;
  g_bubble_grown_for_chat = false;
  g_bubble_ghostwin = nullptr;
#ifdef __linux__
  g_linux_transition_width = 0;
#endif
  g_pill_ghostwin = nullptr;
  g_bubble_minimised = false;
  g_bubble_expanded = false;
  g_bubble_pad_active = false;
  g_pad_saved_valid = false;
  g_pill_rest_sketch = false;
  g_pill_rest_hat = false;
#if defined(__APPLE__) || defined(_WIN32)
  /* The Cinema seat globals only exist where the seat can be set — see the
   * platform guard on their declarations and on the seat functions. */
  g_bubble_seat_valid = false;
  g_pill_cinema_seat_valid = false;
  g_pill_cinema_host = nullptr;
#endif
}

void ED_agent_bubble_window_freed(const void *ghostwin)
{
  agent_ui_cat_scheduler_window_freed(ghostwin);
  if (ghostwin != nullptr) {
    agent_ui_christmas_snow_forget(ghostwin);
  }
  if (ghostwin == g_host_ghostwin || ghostwin == g_bubble_ghostwin) {
    agent_ui_cat_scheduler_forget();
  }
  if (ghostwin == nullptr) {
    return;
  }
  agent_bubble_glass_reset(ghostwin);
  /* Match by GHOST pointer, not by space type: this runs from
   * wm_window_free() for EVERY window, including teardown paths that never
   * pass through wm_window_close() — replacing the window-manager on file
   * load (#wm_close_and_free) frees the previous session's bubble, pill AND
   * host windows directly. Any cached pointer equal to the dying GHOST
   * window is about to dangle; clear exactly those. */
  if (ghostwin == g_bubble_ghostwin) {
    ++g_bubble_motion_generation;
    g_bubble_minimise_pending = false;
    g_bubble_grown_for_chat = false;
    g_bubble_seat_valid = false;
    g_bubble_ghostwin = nullptr;
#ifdef __linux__
    g_linux_transition_width = 0;
#endif
    g_bubble_minimised = false;
    g_bubble_expanded = false;
    g_bubble_pad_active = false;
    g_pad_saved_valid = false;
  }
  if (ghostwin == g_pill_ghostwin) {
    g_pill_ghostwin = nullptr;
  }
  if (ghostwin == g_host_ghostwin) {
    g_host_ghostwin = nullptr;
  }
}

static int agent_bubble_close_all_windows(bContext *C)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  if (wm == nullptr) {
    return 0;
  }

  /* Save the context window — wm_window_close sets CTX_wm_window to the
   * window being closed (for handler teardown), then wm_window_free nulls
   * it.  Callers (file-read preparation, quit-dialog callback) expect a valid
   * context window after this function returns. */
  wmWindow *ctx_win = CTX_wm_window(C);

  /* Save the host handle before destruction — we need to restore focus
   * afterwards because DestroyWindow on Windows transfers activation to
   * the next window in Z-order (often another application). */
  [[maybe_unused]] void *host_ghost = g_host_ghostwin;

  int closed = 0;
  bool closed_one = true;
  while (closed_one) {
    closed_one = false;
    for (wmWindow &win_iter : wm->windows) {
      wmWindow *win = &win_iter;
      if (!agent_bubble_window_contains_space(win)) {
        continue;
      }
      /* Avoid restoring a freed context window. */
      if (win == ctx_win) {
        ctx_win = nullptr;
      }
      wm_window_close(C, wm, win);
      closed++;
      closed_one = true;
      break;
    }
  }

  ED_agent_bubble_windows_closed();

#ifdef _WIN32
  /* Restore focus to the host window so the OS doesn't activate a
   * background application after the bubble HWNDs were destroyed. */
  if (closed > 0) {
    if (host_ghost != nullptr) {
      Mixar_WindowMakeKey(host_ghost);
    }
    else {
      /* Fallback: pick the first remaining window. */
      wmWindow *first = wm->windows.first_as<wmWindow>();
      if (first != nullptr && first->runtime->ghostwin != nullptr) {
        Mixar_WindowMakeKey(first->runtime->ghostwin);
      }
    }
  }
#endif

  /* Restore the context window so callers (file-read preparation, the quit
   * dialog callback, wm_exit_schedule_delayed) still see a valid context
   * window.
   *
   * ctx_win can be freed even when it was not the window the loop selected:
   * wm_window_close() recursively closes child windows (the pill window is a
   * WM child of the bubble window via dialog=true), so closing one bubble
   * window can free another that happened to be the context window — the
   * `win == ctx_win` guard above only catches the directly-selected case.
   * Verify ctx_win is still a live window before restoring it, and fall back
   * to the first surviving non-bubble window so we never dereference a freed
   * pointer in CTX_wm_window_set. */
  bool ctx_win_alive = false;
  for (wmWindow &win_iter : wm->windows) {
    wmWindow *win = &win_iter;
    if (win == ctx_win) {
      ctx_win_alive = true;
      break;
    }
  }
  if (!ctx_win_alive) {
    ctx_win = nullptr;
    for (wmWindow &win_iter : wm->windows) {
      wmWindow *win = &win_iter;
      if (!agent_bubble_window_contains_space(win)) {
        ctx_win = win;
        break;
      }
    }
  }
  if (ctx_win != nullptr) {
    CTX_wm_window_set(C, ctx_win);
  }

  return closed;
}

/* -------------------------------------------------------------------- */
/** \name Space Callbacks
 * \{ */

static SpaceLink *agent_bubble_create(const ScrArea * /*area*/, const Scene * /*scene*/)
{
  ARegion *region;
  SpaceAgentBubble *sbubble = MEM_new<SpaceAgentBubble>("initagentbubble");
  sbubble->spacetype = SPACE_AGENT_BUBBLE;
  /* Mirror SpaceMixieChat init — sel_message_index = -1 means no
   * active selection. The struct is laid out identically to
   * SpaceMixieChat so mixie chat's main region C++ code can read
   * these fields safely via reinterpret_cast. */
  sbubble->sel_message_index = -1;
  sbubble->sel_start = 0;
  sbubble->sel_end = 0;

  /* Header — top.
   *
   * Hosts the status pill (Idle / Running) on the right and acts as
   * the user-visible drag-to-expand affordance: the boundary at the
   * bottom of the header is what the user grabs to grow the body
   * region and reveal chat history. Kept visible by default. */
  region = BKE_area_region_new();
  BLI_addtail(&sbubble->regionbase, region);
  region->regiontype = RGN_TYPE_HEADER;
  region->alignment = RGN_ALIGN_TOP;
  /* Island top chrome: tab strip + card header row. VISIBLE — the transcript
   * needs its own WINDOW region (the chat renderer owns a whole region and
   * its View2D; confining it to a scissored band re-implemented scrolling
   * badly), so the chrome above it lives here. Height is re-synced to the
   * island scale every frame by agent_bubble_composer_region_layout; this is
   * only the first-frame default. The pill window reuses this region for the
   * status capsule (its repair path prunes the others). */
  region->sizey = AGENT_BUBBLE_TOP_CHROME_HEIGHT;

  region = BKE_area_region_new();
  BLI_addtail(&sbubble->regionbase, region);
  region->regiontype = RGN_TYPE_UI;
  region->alignment = RGN_ALIGN_RIGHT;
  region->sizex = 150;
  region->flag |= RGN_FLAG_HIDDEN;

  /* Footer — bottom — input field + send button.
   * Use RGN_TYPE_TOOLS instead of RGN_TYPE_FOOTER because footer regions
   * are size-clamped to ~52 px by Blender's layout system (same fix the
   * mixie chat editor uses). TOOLS regions honor sizey requests.
   *
   * 200 px fits the multi-line input grown to its max (4 lines ≈ 120 px)
   * + the action row with mode dropdown and send button (~40 px) +
   * padding. The user can still drag-resize the region if they want
   * more or less space. */
  region = BKE_area_region_new();
  BLI_addtail(&sbubble->regionbase, region);
  region->regiontype = RGN_TYPE_TOOLS;
  region->alignment = RGN_ALIGN_BOTTOM;
  /* Island bottom chrome: input strip + chip row + card foot. VISIBLE — see
   * the HEADER note above; height re-synced per frame. */
  region->sizey = AGENT_BUBBLE_BOTTOM_CHROME_HEIGHT;

  /* Main — scrollable chat history.
   *
   * Always visible (NO RGN_FLAG_HIDDEN). The hide/un-hide approach
   * via screen.region_toggle was tried multiple times and consistently
   * broke things: panel system not re-initialised after un-hide,
   * streaming stopped working, occasionally double-rendered headers
   * across windows. Keeping the region always visible avoids all of
   * that — the small remaining body-slack (≈ 30 px Blender minimum)
   * is a worthwhile trade for streaming staying intact. */
  region = BKE_area_region_new();
  BLI_addtail(&sbubble->regionbase, region);
  region->regiontype = RGN_TYPE_WINDOW;

  return (SpaceLink *)sbubble;
}

static void agent_bubble_free(SpaceLink *sl)
{
  /* SpaceAgentBubble is layout-identical to SpaceMixieChat — see
   * DNA_space_types.h. Free the per-space MixieChatRuntime via mixie
   * chat's helper (clears layout cache, hover state, etc.). Cast is
   * safe: same field offsets. */
  SpaceMixieChat *smixie = reinterpret_cast<SpaceMixieChat *>(sl);
  mixie_chat_free_runtime(smixie);
  /* The bubble now owns the shared caches formerly cleared by the standalone
   * editor. A surviving bubble/pill rebuilds them on its next draw. */
  footer_cache_clear();
  mixie_chat_clear_property_caches();

  /* NOTE: Do NOT clear g_bubble_ghostwin / g_pill_ghostwin /
   * g_host_ghostwin here. This callback fires for EVERY
   * AGENT_BUBBLE space that gets freed — including the pill window's
   * space and the bubble's space when hidden (on some platforms the
   * WM tears down + rebuilds spaces during hide/show). Clearing
   * unconditionally would nuke the pill pointer when the bubble
   * space is freed, then the restore path finds null pointers and
   * the autoshow creates a duplicate.
   *
   * This is safe ONLY because every path that actually destroys the
   * underlying bubble/pill wmWindow (not just frees this SpaceLink)
   * is required to call ED_agent_bubble_windows_closed() itself —
   * see that function's docstring. A stale-but-not-yet-reset pointer
   * here is fine; a stale pointer some consumer still dereferences
   * after the window is gone is a use-after-free, not "harmless". */
}

static void agent_bubble_init(wmWindowManager * /*wm*/, ScrArea * /*area*/)
{
  /* Phase 1: nothing. The footer's sizey was set in create(); regions
   * stay at their initial sizes. */
}

static SpaceLink *agent_bubble_duplicate(SpaceLink *sl)
{
  SpaceAgentBubble *new_sbubble = static_cast<SpaceAgentBubble *>(MEM_dupalloc_void(sl));
  new_sbubble->runtime = nullptr;
  return (SpaceLink *)new_sbubble;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Header Region — status pill
 * \{ */

void agent_bubble_header_region_init(wmWindowManager * /*wm*/, ARegion *region)
{
  ED_region_header_init(region);
  mixie_chat_ink_header_handler_register(region);
  /* The resting capsule consists entirely of HEADER, unlike the open
   * composer's WINDOW/TOOLS regions. Its drop poll checks native identity. */
  ListBaseT<wmDropBox> *dropboxes = WM_dropboxmap_find(
      "Agent Bubble Pill", SPACE_AGENT_BUBBLE, RGN_TYPE_HEADER);
  WM_event_add_dropbox_handler(&region->runtime->handlers, dropboxes);
}

void agent_bubble_header_region_draw(const bContext *C, ARegion *region)
{
  /* Two windows share this region type: the BUBBLE's header is the island's
   * top chrome (tab strip + card header row), the PILL's header is the status
   * capsule. */
  if (!agent_bubble_window_is_pill(C)) {
    agent_bubble_fill_region_backdrop(region);
    AgentIslandState state;
    AgentIslandLayout layout;
    if (agent_bubble_island_begin(C, region, &state, &layout)) {
      agent_ui_draw_island(region, &layout, &state);
      agent_bubble_island_end();
      agent_bubble_island_controls_header(C, region, &layout, &state);

      if (agent_ui_tab_shows_chat(AgentTabId(state.active_tab)) && state.ink_visible) {
        mixie_chat_draw_ink_strokes_for_region(C, region);
      }
    }
    return;
  }

  /* PILL path below.
   *
   * Structured so that EVERY code path paints the capsule. The earlier shape
   * cleared the framebuffer first and bailed if the window context or the OS
   * size query was missing — those frames composited as the bare window
   * backdrop, a flat theme-grey flash alternating with the capsule, i.e. the
   * pill "blinking". Size comes from the OS when available (wmWindow/region
   * rects for this window are never updated after Mixar_WindowForceSize) and
   * falls back to the region rect, which always exists. */
  float pill_w = float(BLI_rcti_size_x(&region->winrct) + 1);
  float pill_h = float(BLI_rcti_size_y(&region->winrct) + 1);
  const wmWindow *win = CTX_wm_window(C);
  if (win && win->runtime->ghostwin) {
    int os_w = 0;
    int os_h = 0;
#if defined(__APPLE__) || defined(_WIN32)
    Mixar_WindowGetContentPixelSize(win->runtime->ghostwin, &os_w, &os_h);
#endif
    if (os_w > 0 && os_h > 0) {
      pill_w = float(os_w);
      pill_h = float(os_h);
    }
  }

  /* The pill's region rect hangs below the window (winrct.ymin is negative —
   * the rects were laid out for the temp-window size and never updated), so
   * region-local (0,0) is NOT the window's bottom-left. Two consequences,
   * both fixed here: rows of the region outside the capsule showed the bare
   * backdrop (paint a bed over the WHOLE region first), and the capsule drawn
   * at region-local origin landed shifted down (translate so it is drawn in
   * window coordinates). */
  rctf region_rect;
  region_rect.xmin = 0.0f;
  region_rect.xmax = float(region->winx);
  region_rect.ymin = 0.0f;
  region_rect.ymax = float(region->winy);
  /* Replace the complete region with the premultiplied native-frost wash. */
  float wash[4] = AGENT_COL_GLASS_WASH;
#if defined(WIN32) || defined(__linux__)
  agent_bubble_composited_island_wash(wash);
#endif
  const float bed[4] = {0.02f, 0.02f, 0.02f, 1.0f};
  if (agent_bubble_pill_bed_is_transparent()) {
    agent_bubble_replace_frost_wash(&region_rect, wash);
  }
  else {
    GPU_blend(GPU_BLEND_NONE);
    ui::draw_roundbox_corner_set(ui::CNR_ALL);
    ui::draw_roundbox_4fv(&region_rect, true, 0.0f, bed);
  }

  AgentIslandState state;
  agent_ui_state_gather(C, &state, /*pill=*/true);
  GPU_matrix_push();
  GPU_matrix_translate_2f(float(-region->winrct.xmin), float(-region->winrct.ymin));
  agent_ui_draw_status_pill(region, pill_w, pill_h, &state);
  GPU_matrix_pop();

  if (pill_w > pill_h * 4.0f) {
    /* Christmas snow on the resting pill: a composite per snow frame. */
    agent_ui_christmas_snow_arm(C, win);
    /* The Sketch caret's blink edge and the live ECG share the cat's one timer. */
    agent_ui_cat_schedule(win,
                          region,
                          g_host_ghostwin,
                          std::min(agent_ui_cat_motion_next_frame(region),
                                   agent_ui_pill_draft_next_frame()));
  }
  else {
    agent_ui_cat_scheduler_forget(region);
  }
}

/* Overlay pass — runs on EVERY window composite, drawing straight into the
 * window framebuffer (wm_draw_window_onscreen), unlike the regular draw which
 * paints into a cached per-region offscreen buffer that is then blitted.
 * That cached buffer is freed whenever Blender thinks the region resized and
 * is only repainted on the next tagged redraw — in the gap, composites
 * blitted NOTHING for this region and the pill flashed as the bare window
 * backdrop. Painting the capsule here as well means every composite shows a
 * pill no matter what state the region buffer is in. wm_region_draw_overlay
 * calls wmViewport(&region->winrct) first, which already establishes the
 * region pixel-space ortho the pill painter expects. */
static void agent_bubble_header_region_draw_overlay(const bContext *C, ARegion *region)
{
  /* Only the pill needs the every-composite repaint; re-running the bubble's
   * header path here would rebuild its ui::Block outside the normal draw. */
  if (agent_bubble_window_is_pill(C)) {
    agent_bubble_header_region_draw(C, region);
    return;
  }
  agent_ui_christmas_snow_draw(C, region);
}

/* Christmas snowfall over the island's other regions. Overlay pass, so a snow
 * frame composites over the cached region buffers instead of repainting the
 * transcript or the composer (agent_ui_christmas_snow.cc). */
static void agent_bubble_island_region_draw_overlay(const bContext *C, ARegion *region)
{
  if (!agent_bubble_window_is_pill(C)) {
    agent_ui_christmas_snow_draw(C, region);
  }
}

/** \} */

/* Main + footer regions are wired to mixie chat's custom-drawn
 * callbacks in spacetype registration below. SpaceAgentBubble is
 * layout-identical to SpaceMixieChat, so the chat history renders
 * with full markdown / message bubbles / scroll-to-bottom and the
 * composer renders with auto-grow / attachments / send button. */


/* -------------------------------------------------------------------- */
/** \name Operator and Keymap Registration
 * \{ */

/* (Mixar_* extern declarations and AGENT_BUBBLE_* dimension defines
 * live near the top of this file — moved up there so
 * agent_bubble_create() can reference the region heights it needs to
 * set on the regions it constructs.) */

/* -------------------------------------------------------------------- */
/** \name Show Agent Bubble Window Operator
 *
 * Opens the AGENT_BUBBLE editor in a small chrome-less TEMP window via
 * WM_window_open_temp — same code path Blender uses for the
 * Preferences / Drivers Editor / Info Log popups. The result is a
 * dedicated window with a single AGENT_BUBBLE area, no workspace tabs
 * or topbar — visually a popup, not a second main window.
 *
 * Two extra steps on top of the upstream pattern:
 *   1. dialog=true so the window is created as a child of the parent
 *      and stays above it (NSWindowAbove on macOS) when the user
 *      clicks back on the main window. Without this the bubble drops
 *      behind the main window the moment focus leaves.
 *   2. Mixar_WindowSetChromeless to strip the macOS title bar and
 *      traffic-light buttons. dialog=true alone hides the minimize
 *      button but leaves close + zoom + the title bar visible.
 *
 * The Python wrapper (mixar.agent_bubble_open_window) calls this op,
 * and the Window menu hook in the agent_bubble_module bootstrap also
 * invokes it directly.
 * \{ */

static wmOperatorStatus agent_bubble_show_window_exec(bContext *C, wmOperator *op)
{
  BubbleOpenScope opening;
  const bool start_minimised = RNA_boolean_get(op->ptr, "start_minimised");

  /* Stash the window the op was invoked from BEFORE WM_window_open
   * runs (which switches CTX_wm_window to the new bubble window).
   * Used later by the minimise / restore paths to re-parent the
   * pill onto Mixar's main NSWindow so it tracks the user's drags
   * instead of staying pinned to a screen coordinate.
   *
   * Skip this when the op is invoked WITH the bubble already as the
   * active context (e.g. workspace-change autoshow firing while the
   * bubble has focus) — we only want a "main" window pointer here. */
  {
    wmWindow *invoker = CTX_wm_window(C);
    if (invoker != nullptr && invoker->runtime->ghostwin != nullptr &&
        invoker->runtime->ghostwin != g_bubble_ghostwin &&
        invoker->runtime->ghostwin != g_pill_ghostwin)
    {
      g_host_ghostwin = invoker->runtime->ghostwin;
      wm_glass_placement_changed();
    }
  }

#ifdef __linux__
  if (g_bubble_ghostwin) {
    if (g_bubble_minimised && !start_minimised) {
      return WM_operator_name_call(C, "MIXAR_OT_bubble_restore",
                                   wm::OpCallContext::ExecDefault, nullptr, nullptr);
    }
    if (!start_minimised) {
      Mixar_WindowMakeKey(g_bubble_ghostwin);
      agent_bubble_composer_focus_request(C, g_bubble_ghostwin);
    }
    return OPERATOR_FINISHED;
  }
#endif

#if defined(__APPLE__) || defined(_WIN32)
  if (!start_minimised && agent_bubble_repair_existing_windows(C)) {
    return OPERATOR_FINISHED;
  }

  /* If the bubble already exists but is currently MINIMISED (the
   * user clicked the yellow traffic light, then asked to "Open
   * Agent Bubble Window" again from the Window menu), restore the
   * existing bubble instead of spawning a duplicate. WM_window_open's
   * temp-reuse dedup misses this case because the bubble window was
   * orderOut'd — it's still alive but hidden, and the dedup loop
   * doesn't always see hidden temp windows.
   *
   * Mirrors mixar_bubble_restore_exec: snap the bubble to the host's
   * current centre-bottom, orderFront, detach the pill from the
   * host, re-attach it to the bubble. */
  if (g_bubble_ghostwin != nullptr && g_bubble_minimised) {
    if (start_minimised) {
      if (g_pill_ghostwin != nullptr) {
        pill_rest_mode_refresh(CTX_wm_manager(C));
        pill_set_size(C, pill_rest_window_width(), pill_rest_height(), pill_rest_radius());
        pill_rest_shape_apply(g_pill_ghostwin);
      }
      if (g_pill_ghostwin != nullptr && g_host_ghostwin != nullptr) {
        pill_seat_on_host();
#ifdef __APPLE__
        Mixar_WindowOrderFront(g_pill_ghostwin);
        wm_glass_placement_changed();
#endif
      }
      return OPERATOR_FINISHED;
    }

    return WM_operator_name_call(C, "MIXAR_OT_bubble_restore",
                                 wm::OpCallContext::ExecDefault, nullptr, nullptr);
  }

  /* An OPEN island belongs to the user. A pill-only autoshow that lands
   * while it is open (the file-load retry tick, a workspace change) used to
   * fall through WM_window_open's dedup into the start_minimised block below
   * and collapse the chat mid-conversation — read as "the island minimises
   * on its own". Leave it exactly as it is. */
  if (start_minimised && g_bubble_ghostwin != nullptr && !g_bubble_minimised) {
    return OPERATOR_FINISHED;
  }
#endif

  /* WM_window_open with temp=true dedupes against existing temp
   * windows of the same space type (see the temp-reuse loop in
   * WM_window_open), so repeated invocations focus the existing
   * bubble rather than spawning another. */
  rcti rect;
  rect.xmin = 0;
  rect.ymin = 0;
  rect.xmax = AGENT_BUBBLE_DEFAULT_WIDTH;
  rect.ymax = agent_bubble_collapsed_height_for_current_attachments(C);

  wmWindow *win = WM_window_open(C,
                                 IFACE_("Agent Bubble"),
                                 &rect,
                                 SPACE_AGENT_BUBBLE,
                                 /*toplevel=*/false,
                                 /*dialog=*/true,
                                 /*temp=*/true,
                                 WIN_ALIGN_PARENT_CENTER,
                                 /*area_setup_fn=*/nullptr,
                                 /*area_setup_user_data=*/nullptr);
  if (win == nullptr) {
    BKE_report(op->reports, RPT_ERROR, "Failed to open Agent Bubble window");
    return OPERATOR_CANCELLED;
  }

#ifdef __linux__
  g_bubble_ghostwin = win->runtime->ghostwin;
  g_bubble_minimised = false;
  g_bubble_grown_for_chat = false;
  /* Below this floor the island can no longer draw usable controls. Enforce
   * its usable size in the window manager itself, before interactive resizing. */
  Mixar_WindowSetCustomDecoration(
      win->runtime->ghostwin, AGENT_BUBBLE_MIN_WIDTH, AGENT_BUBBLE_DEFAULT_HEIGHT,
      AGENT_BUBBLE_CORNER_RADIUS);
  agent_bubble_glass_reset(win->runtime->ghostwin);
  agent_bubble_glass_request(C, win->runtime->ghostwin, false);
  WM_event_add_notifier(C, NC_SCREEN | NA_EDITED, WM_window_get_active_screen(win));
  if (start_minimised) {
    return WM_operator_name_call(C, "MIXAR_OT_bubble_minimise",
                                 wm::OpCallContext::ExecDefault, nullptr, nullptr);
  }
  agent_bubble_composer_focus_request(C, g_bubble_ghostwin);
#endif

#if defined(__APPLE__) || defined(_WIN32)
  if (win->runtime->ghostwin != nullptr) {
#ifdef __APPLE__
    /* Tag this NSWindow as a non-blocking floating dock so
     * hasDialogWindow() exempts it from the modal-dialog gate.
     * Without this tag, BlenderWindow.canBecomeKeyWindow blocks the
     * main Mixar window from becoming the macOS key window while the
     * bubble is open — meaning viewport shortcuts and mixie chat
     * typing receive no keystrokes. Must be set BEFORE any user
     * interaction (clicking back on the main window). */
    Mixar_WindowMarkAsFloatingDock(win->runtime->ghostwin);

    /* Pin the bubble to its parent's Space so it doesn't leak onto
     * another Space when the user swipes away from a full-screen
     * Mixar (the three-finger gesture / Mission Control). Without
     * this the floating bubble surfaces on top of whatever window is
     * in the Space the user switched to. See Mixar_WindowBindToParentSpace. */
    Mixar_WindowBindToParentSpace(win->runtime->ghostwin);
#endif

    /* Strip traffic lights + title bar. Safe to call on the dedup-
     * reused window too — chromeless state persists. */
    Mixar_WindowSetChromeless(win->runtime->ghostwin, true);

    /* Pin the bubble to NSFloatingWindowLevel so it stays visible
     * above the rest of Mixar's interface no matter where the user
     * clicks. The dialog=true child-window relationship was supposed
     * to do this but kept losing the bubble behind the main window
     * across various click scenarios — Floating level is the
     * reliable OS-level mechanism. */
    Mixar_WindowSetFloatingLevel(win->runtime->ghostwin);

    /* Hide the bubble when Mixar deactivates (user alt-tabs to
     * another app). Without this, the floating level keeps the
     * bubble visible above other apps' windows too — the
     * cross-app leak the user reported. AppKit handles the
     * orderOut/orderFront automatically based on app activation. */
    Mixar_WindowSetHidesOnDeactivate(win->runtime->ghostwin, true);

    /* Round the window corners to match the Figma's soft popup look.
     * Done after Chromeless so the title-bar style mask is already
     * settled — corner-rounding sets opaque=NO + clearColor which
     * doesn't play nicely with subsequent style-mask changes. */
    Mixar_WindowSetCornerRadius(win->runtime->ghostwin, AGENT_BUBBLE_CORNER_RADIUS);
    /* Order matters on macOS: rounding is what makes the window non-opaque,
     * and this asks the platform to give that opacity up. */
    agent_bubble_glass_reset(win->runtime->ghostwin);
    agent_bubble_glass_request(C, win->runtime->ghostwin, false);

    /* Force the actual NSWindow size to our requested dimensions.
     * Without this, WM_window_open's std::max-with-{200,150} clamping
     * and the OS contentMinSize floor can compose to leave the
     * window at unpredictable sizes (often much smaller than what we
     * asked for, causing the footer to collapse). */
    const int collapsed_height = agent_bubble_collapsed_height_for_current_attachments(C);
    bubble_force_size_and_refresh(
        C, win->runtime->ghostwin, AGENT_BUBBLE_DEFAULT_WIDTH, collapsed_height);
    bubble_set_min_content_size(win->runtime->ghostwin, collapsed_height);

    /* Anchor the bubble at the centre-bottom of Mixar's HOST
     * window (not the screen). WM_window_open used
     * WIN_ALIGN_PARENT_CENTER which centres on the parent window's
     * geometric centre — fine for an editor popup but the wrong
     * rest position for a chat dock. The Figma spec, the pill's
     * minimised position, and the user's mental model all sit the
     * bubble near the bottom of Mixar's window. Anchoring to the
     * host's frame (instead of the screen) keeps the bubble inside
     * Mixar even when Mixar is small/non-fullscreen — earlier
     * builds that snapped to the screen put the bubble visually
     * "below Mixar" if Mixar didn't fill the screen. */
    if (g_host_ghostwin != nullptr) {
      Mixar_WindowSnapToCentreBottomOfWindow(win->runtime->ghostwin,
                                             g_host_ghostwin,
                                             AGENT_BUBBLE_BOTTOM_MARGIN);
    }
    else {
      Mixar_WindowSnapToCentreBottom(win->runtime->ghostwin,
                                     AGENT_BUBBLE_BOTTOM_MARGIN);
    }

    /* Pin the OS-level minimum to the current collapsed bubble size so the
     * attachment-aware layout is also the smallest manually resizable layout. */
    bubble_set_min_content_size(win->runtime->ghostwin, collapsed_height);

    /* Stash the bubble's ghostwin pointer so the
     * minimise / restore / expand ops can address it later
     * regardless of which window the user invokes them from. Reset
     * the minimised flag because a freshly-opened bubble starts
     * visible. */
    g_bubble_ghostwin = win->runtime->ghostwin;
    g_bubble_minimised = false;
    g_bubble_expanded = false;
    g_bubble_had_pending_attachments = false;
    g_bubble_last_min_height = 0;

#ifdef _WIN32
    /* On Win32, GWLP_HWNDPARENT only controls Z-order — it does NOT
     * auto-track position like macOS child windows.  Install a
     * SetWinEventHook that maintains the bubble's relative offset
     * to the host, so it follows when the host moves between screens. */
    if (g_host_ghostwin != nullptr) {
      Mixar_WindowSetParentTracked(g_bubble_ghostwin, g_host_ghostwin);
    }
#else
    /* Match the restore path on macOS: make the bubble a child of
     * the main Mixar window immediately after first open. Without
     * this initial parent relationship AppKit treats the bubble as a
     * separate floating window until the user minimises/restores it,
     * which can hide it when focus returns to another Mixar editor. */
    if (g_host_ghostwin != nullptr) {
      Mixar_WindowSetParentPlain(g_bubble_ghostwin, g_host_ghostwin);
    }
#endif

    /* Floating status-pill child window.
     *
     * Only create one if this bubble doesn't already have a child
     * pill — otherwise repeated open calls (e.g. user clicks Window
     * menu twice) would spawn duplicate pills that all stack above
     * the bubble. The bubble itself dedups via WM_window_open's
     * temp-reuse loop; we mirror the dedup for the pill via
     * Mixar_WindowHasChildWindow.
     *
     * The pill is opened with temp=false so its own AGENT_BUBBLE
     * area doesn't get caught by the temp-reuse dedup that returned
     * the bubble window above. After creation:
     *   1. Hide WINDOW + TOOLS regions so only HEADER renders (the
     *      header drawer detects pill-mode by window width and
     *      renders just the status text, no drag handle).
     *   2. Apply chromeless + rounded corners + small forced size
     *      + tiny content-min to allow the small dimensions.
     *   3. Position above the bubble's top-left.
     *   4. Attach as macOS child window of the bubble so the pill
     *      tracks the bubble's position automatically when the user
     *      drags the bubble around the screen, and closes when the
     *      bubble closes. */
    if (!Mixar_WindowHasChildWindow(win->runtime->ghostwin)) {
      rcti pill_rect;
      pill_rect.xmin = 0;
      pill_rect.ymin = 0;
      const bool pill_hat = agent_ui_christmas_enabled(CTX_wm_manager(C));
      pill_rect.xmax = pill_compact_width(pill_hat);
      pill_rect.ymax = pill_compact_height(pill_hat);

      wmWindow *pill_win = WM_window_open(C,
                                          IFACE_("Agent Bubble Status"),
                                          &pill_rect,
                                          SPACE_AGENT_BUBBLE,
                                          /*toplevel=*/false,
                                          /*dialog=*/true,
                                          /*temp=*/false,
                                          WIN_ALIGN_PARENT_CENTER,
                                          /*area_setup_fn=*/nullptr,
                                          /*area_setup_user_data=*/nullptr);

      if (pill_win != nullptr) {
        /* Hide the WINDOW (body) and TOOLS (footer) regions on the
         * pill — only the HEADER region should render content. The
         * header.py drawer recognises pill-mode by checking the
         * window width (small ≈ pill, large ≈ main bubble). */
        bScreen *pill_screen = WM_window_get_active_screen(pill_win);
        if (pill_screen != nullptr) {
          ScrArea *pill_area = static_cast<ScrArea *>(
              pill_screen->areabase.first());
          if (pill_area != nullptr) {
            /* DELETE (don't just hide) the WINDOW + TOOLS regions on
             * the pill area.
             *
             * RGN_FLAG_HIDDEN keeps the region in the area's
             * regionbase and Blender draws a small click-to-expand
             * arrow at the region's edge so the user can re-show it.
             * Inside the pill that arrow rendered as a sharp-cornered
             * notch poking through the rounded contentView — visible
             * to the user as a stray "^" in the bottom-right of the
             * pill plus a darker rectangle behind the label.
             *
             * Removing the regions outright means there's nothing
             * for Blender to draw an azone on, and the HEADER region
             * (made dynamically tall by our area.cc patch + the
             * sizey assignment below) covers the entire pill with a
             * single consistent background. */
            SpaceType *st = BKE_spacetype_from_id(SPACE_AGENT_BUBBLE);
            ARegion *region = pill_area->regionbase.first_as<ARegion>();
            while (region != nullptr) {
              ARegion *next = region->next;
              if (region->regiontype == RGN_TYPE_WINDOW ||
                  region->regiontype == RGN_TYPE_TOOLS ||
                  region->regiontype == RGN_TYPE_CHANNELS ||
                  region->regiontype == RGN_TYPE_UI)
              {
                ED_region_exit(C, region);
                BLI_remlink(&pill_area->regionbase, region);
                BKE_area_region_free(st, region);
                MEM_delete_void(static_cast<void *>(region));
              }
              else if (region->regiontype == RGN_TYPE_HEADER) {
                /* Stretch the HEADER to fill the entire pill window.
                 * Our area.cc overlay patch honours region->sizey for
                 * SPACE_AGENT_BUBBLE headers (default Blender clamps
                 * every header to ED_area_headersize). */
                region->sizey = pill_compact_height(pill_hat);
                region->flag &= ~RGN_FLAG_DYNAMIC_SIZE;
                /* The BUBBLE hides its HEADER — the island paints that band
                 * itself. On the PILL this region is the whole window, and it
                 * is what draws the status pill, so it has to be visible. */
                region->flag &= ~RGN_FLAG_HIDDEN;
              }
              region = next;
            }
            /* ED_area_init signature: (bContext *C, const wmWindow *win,
             * ScrArea *area). Pass C directly — earlier versions
             * passed CTX_wm_manager(C) here which doesn't compile. */
            ED_area_init(C, pill_win, pill_area);
          }
        }

        if (pill_win->runtime->ghostwin != nullptr) {
#ifdef __APPLE__
          /* Tag the pill as a non-blocking floating dock too — same
           * reason as the bubble: keeps hasDialogWindow() from
           * blocking the main window's key-window eligibility. */
          Mixar_WindowMarkAsFloatingDock(pill_win->runtime->ghostwin);

          /* Pin the pill to its parent's Space too — when the bubble
           * is minimised the pill is detached and re-parented onto the
           * host window, so it must carry the same Space-binding to
           * avoid leaking onto another Space in full-screen Mixar. */
          Mixar_WindowBindToParentSpace(pill_win->runtime->ghostwin);
#endif

          /* Borderless (NOT chromeless): chromeless leaves the
           * styleMask with TITLED + transparent title bar, which on
           * the small pill window rendered as a darker band across
           * the top (the "two background colours" the user
           * reported). Borderless removes the title bar entirely so
           * the pill's contentView fills the frame with a single
           * solid colour. */
          Mixar_WindowSetBorderless(pill_win->runtime->ghostwin);
          agent_bubble_glass_reset(pill_win->runtime->ghostwin);
          agent_bubble_glass_request(C, pill_win->runtime->ghostwin, true);

          /* Pin the pill to floating level too. As a child window of
           * the bubble it'd inherit the bubble's level, but when the
           * user minimises the bubble we detach the pill and need
           * it to stay above other windows on its own. */
          Mixar_WindowSetFloatingLevel(pill_win->runtime->ghostwin);

          /* Pill also hides when Mixar deactivates — same anti-leak
           * treatment as the bubble. */
          Mixar_WindowSetHidesOnDeactivate(pill_win->runtime->ghostwin, true);

          /* Half-height corner radius gives a true pill silhouette
           * (fully rounded left + right ends) rather than a small
           * rounded rectangle. */
          pill_compact_shape_apply(pill_win->runtime->ghostwin, pill_hat);

          /* Override macOS contentMinSize so setFrame can shrink to
           * the small pill dimensions. 40×20 is well below our 80×26
           * target so the resize isn't clamped. */
          Mixar_WindowSetMinContentSize(pill_win->runtime->ghostwin, 40, 20);
          Mixar_WindowForceSize(pill_win->runtime->ghostwin,
                                pill_compact_width(pill_hat),
                                pill_compact_height(pill_hat));

          /* Position pill above bubble's top-left, with the gap. */
          Mixar_WindowPositionAboveParent(pill_win->runtime->ghostwin,
                                          win->runtime->ghostwin,
                                          /*offset_x=*/pill_compact_offset_x(pill_hat),
                                          /*offset_y=*/AGENT_BUBBLE_PILL_GAP);

          /* Attach as macOS child window — pill follows bubble's
           * frame automatically and closes with it. */
          Mixar_WindowSetParent(pill_win->runtime->ghostwin, win->runtime->ghostwin);

          /* Stash the pill ghostwin too — needed by the minimise /
           * restore ops which detach + re-attach the pill from the
           * bubble. */
          g_pill_ghostwin = pill_win->runtime->ghostwin;
        }
      }
    }

#ifdef __APPLE__
    /* Force a full Blender redraw so the bubble doesn't show stale
     * framebuffer content on its first visible frame. Must happen
     * AFTER all setup (size, parent, pill) and BEFORE the optional
     * start-minimised path which hides the bubble again. */
    if (!start_minimised) {
      Mixar_WindowOrderFront(g_bubble_ghostwin);
      wm_glass_placement_changed();
    }
#endif

    /* Optional: start in minimised (pill-only) state.
     *
     * Used by the workspace-change-after-explicit-close autoshow path
     * (see _on_workspace_change in agent_bubble_module.py): the user
     * closed the bubble on purpose, but flipping workspaces should
     * still surface the agent's status without forcing the full
     * window back. We do the minimise here, before AppKit pumps the
     * run loop and renders a frame, so there's no visible flash of
     * the full bubble appearing-then-vanishing.
     *
     * Mirrors mixar_bubble_minimise_exec exactly: detach the pill,
     * orderOut the bubble, anchor the pill at the centre-bottom of
     * Mixar's host window (so it tracks the user's drags), set the
     * minimised flag. */
    if (start_minimised) {
      Mixar_WindowSetHidesOnDeactivate(g_bubble_ghostwin, false);
      pill_rest_mode_refresh(CTX_wm_manager(C));
      pill_set_size(C, pill_rest_window_width(), pill_rest_height(), pill_rest_radius());
      pill_rest_shape_apply(g_pill_ghostwin);
#ifdef _WIN32
      /* Win32: re-parent pill directly bubble→host so it's never
       * an unowned visible window (avoids Alt+Tab race).  Then
       * detach bubble from host and hide it. */
      if (g_pill_ghostwin != nullptr && g_host_ghostwin != nullptr) {
        pill_seat_on_host();
      }
      if (g_host_ghostwin != nullptr) {
        Mixar_WindowDetachFromParent(g_bubble_ghostwin, g_host_ghostwin);
      }
#else
      /* macOS: detach pill from bubble first (AppKit cascades hide
       * to children), then detach bubble from host. */
      if (g_pill_ghostwin != nullptr) {
        Mixar_WindowDetachFromParent(g_pill_ghostwin, g_bubble_ghostwin);
      }
      if (g_host_ghostwin != nullptr) {
        Mixar_WindowDetachFromParent(g_bubble_ghostwin, g_host_ghostwin);
      }
#endif
      Mixar_WindowOrderOut(g_bubble_ghostwin);
      wm_glass_placement_changed();
      /* Same seat as the manual minimise path: anchored to the host (its
       * Move + Resize observers keep the pill pinned across drags within a
       * monitor, across monitors, and host resizes), or screen-snapped when
       * no host window is known. */
      pill_seat_on_host();
      g_bubble_minimised = true;
    }

    /* Return keyboard focus to the host so viewport shortcuts keep
     * working.  WM_window_open calls makeKeyAndOrderFront which steals
     * focus — we undo that here. */
    if (g_host_ghostwin != nullptr) {
      Mixar_WindowMakeKey(g_host_ghostwin);
    }
  }
#endif

  return OPERATOR_FINISHED;
}

void MIXAR_OT_agent_bubble_show_window(wmOperatorType *ot)
{
  ot->name = "Show Agent Bubble Window";
  /* C-style idname; Blender exposes it to Python as
   * bpy.ops.mixar.agent_bubble_show_window. Using the dotted form
   * here would silently break Python lookup (same gotcha
   * mixie_chat_agent_bubble.cc warns about). */
  ot->idname = "MIXAR_OT_agent_bubble_show_window";
  ot->description =
      "Open the Agent Bubble chat in a small floating Blender window";

  ot->exec = agent_bubble_show_window_exec;
  /* No poll — universally callable. The exec handles the no-context
   * failure case via WM_window_open_temp returning nullptr. */

  /* start_minimised: open in pill-only state (full bubble window
   * hidden, pill snapped to centre-bottom). Used by the workspace-
   * change autoshow when the user has explicitly closed the bubble:
   * we still want the agent's status surfaced but not the full chat.
   * Default false so all existing call sites get the unchanged
   * "open the full bubble" behaviour. */
  RNA_def_boolean(ot->srna,
                  "start_minimised",
                  false,
                  "Start Minimised",
                  "Open with the full bubble window hidden and only the "
                  "status pill visible at the centre-bottom");
}

static wmOperatorStatus agent_bubble_purge_windows_exec(bContext *C, wmOperator *op)
{
  const int closed = agent_bubble_close_all_windows(C);
  RNA_int_set(op->ptr, "closed_count", closed);
  return OPERATOR_FINISHED;
}

void MIXAR_OT_agent_bubble_purge_windows(wmOperatorType *ot)
{
  ot->name = "Purge Agent Bubble Windows";
  ot->idname = "MIXAR_OT_agent_bubble_purge_windows";
  ot->description = "Close all transient Agent Bubble overlay windows";

  ot->exec = agent_bubble_purge_windows_exec;

  RNA_def_int(ot->srna,
              "closed_count",
              0,
              0,
              INT_MAX,
              "Closed Count",
              "Number of Agent Bubble windows closed",
              0,
              INT_MAX);
}

/* Bring Mixar in front of every other application. The sign-in flow calls
 * it (Python idname: mixar.activate_app) once a browser SSO login has
 * SUCCEEDED, so the user lands back in the app they were signing into;
 * it is never called on a failed or cancelled login. macOS activates the
 * app, Windows foregrounds the main window, elsewhere it is a no-op
 * (OPERATOR_CANCELLED, which the Python wrapper reads as "not done").
 * Window order and the bubble's own activation rules are untouched. */
static wmOperatorStatus mixar_activate_app_exec(bContext *C, wmOperator * /*op*/)
{
#if defined(__APPLE__) || defined(_WIN32)
  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = CTX_wm_window(C);
  if (win == nullptr && wm != nullptr) {
    win = wm->windows.first_as<wmWindow>();
  }
  /* Walk up to the top-level window: a timer may run with a bubble or
   * dialog window in context, and the foreground target is the main one. */
  while (win != nullptr && win->parent != nullptr) {
    win = win->parent;
  }
  void *ghostwin = nullptr;
  if (win != nullptr && win->runtime != nullptr) {
    ghostwin = win->runtime->ghostwin;
  }
  Mixar_AppActivate(ghostwin);
  return OPERATOR_FINISHED;
#else
  UNUSED_VARS(C);
  return OPERATOR_CANCELLED;
#endif
}

void MIXAR_OT_activate_app(wmOperatorType *ot)
{
  ot->name = "Activate Mixar";
  ot->idname = "MIXAR_OT_activate_app";
  ot->description = "Bring Mixar in front of other applications";

  ot->exec = mixar_activate_app_exec;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Set Agent Bubble Window Size Operator
 *
 * Python-callable wrapper around Mixar_WindowForceSize. The
 * mixar.bubble_toggle_history operator invokes this from Python to
 * grow/shrink the bubble window in lockstep with the body region's
 * hidden state. Width/height are Blender pixel dimensions; the Cocoa
 * helper converts to AppKit points before applying the frame-rect
 * conversion and contentMinSize override that lets us shrink below
 * macOS's normal floor.
 * \{ */

static wmOperatorStatus mixar_bubble_set_size_exec(bContext *C, wmOperator *op)
{
  wmWindow *win = CTX_wm_window(C);
  if (win == nullptr || win->runtime->ghostwin == nullptr) {
    return OPERATOR_CANCELLED;
  }

  const int width = RNA_int_get(op->ptr, "width");
  const int height = RNA_int_get(op->ptr, "height");

#if defined(__APPLE__) || defined(_WIN32)
  bubble_force_size_and_refresh(C, win->runtime->ghostwin, width, height);
  bubble_set_min_content_size(win->runtime->ghostwin,
                              agent_bubble_collapsed_height_for_current_attachments(C));
#  ifdef __APPLE__
  Mixar_WindowOrderFront(win->runtime->ghostwin);
  wm_glass_placement_changed();
#  endif
#elif defined(__linux__)
  if (g_bubble_minimised) {
    return OPERATOR_CANCELLED;
  }
  const int target_width = std::max(width, AGENT_BUBBLE_MIN_WIDTH);
  const int target_height = std::max(height, AGENT_BUBBLE_DEFAULT_HEIGHT);
  if (!Mixar_WindowSetNativeSize(win->runtime->ghostwin, target_width, target_height)) {
    return OPERATOR_CANCELLED;
  }
  linux_bubble_track_geometry(target_width, target_height);
#else
  (void)width;
  (void)height;
#endif

  return OPERATOR_FINISHED;
}

static wmOperatorStatus mixar_bubble_window_begin_resize_exec(bContext *C, wmOperator *op)
{
#ifdef __linux__
  wmWindow *win = CTX_wm_window(C);
  g_linux_transition_width = 0;
  if (win && !g_bubble_minimised &&
      win->runtime->ghostwin == g_bubble_ghostwin &&
      Mixar_WindowBeginNativeResize(g_bubble_ghostwin, RNA_int_get(op->ptr, "edges")))
  {
    return OPERATOR_FINISHED;
  }
#endif
  return OPERATOR_CANCELLED;
}

static void MIXAR_OT_bubble_window_begin_resize(wmOperatorType *ot)
{
  ot->name = "Resize Agent Window";
  ot->idname = "MIXAR_OT_bubble_window_begin_resize";
  ot->description = "Drag to resize the agent conversation";
  ot->invoke = [](bContext *C, wmOperator *op, const wmEvent *) {
    return mixar_bubble_window_begin_resize_exec(C, op);
  };
  ot->exec = mixar_bubble_window_begin_resize_exec;
  ot->flag = OPTYPE_INTERNAL;
  RNA_def_int(ot->srna, "edges", 10, 1, 10, "Edges", "Native resize edges", 1, 10);
}

void MIXAR_OT_bubble_set_size(wmOperatorType *ot)
{
  ot->name = "Set Agent Bubble Window Size";
  ot->idname = "MIXAR_OT_bubble_set_size";
  ot->description = "Internal: resize the Agent Bubble floating window";

  ot->exec = mixar_bubble_set_size_exec;

  RNA_def_int(ot->srna,
              "width",
              AGENT_BUBBLE_DEFAULT_WIDTH,
              100,
              4000,
              "Width",
              "Target window width in Blender pixels",
              100,
              4000);
  RNA_def_int(ot->srna,
              "height",
              AGENT_BUBBLE_DEFAULT_HEIGHT,
              100,
              4000,
              "Height",
              "Target window height in Blender pixels",
              100,
              4000);
}

/**
 * Force a refresh of the bubble window — same proven path used by
 * minimize / restore / expand.  This is the only reliable way on
 * Windows to make a temp window repaint; Python's area.tag_redraw()
 * sets internal flags but doesn't generate a GHOST event to wake the
 * draw loop for non-focused windows.
 */
static void agent_bubble_force_redraw(bContext *C)
{
  if (g_bubble_ghostwin == nullptr || g_bubble_minimised) {
    return;
  }
  wmWindowManager *wm = CTX_wm_manager(C);
  if (wm == nullptr) {
    return;
  }
  for (wmWindow &w_iter : wm->windows) {
    wmWindow *w = &w_iter;
    if (w->runtime->ghostwin != g_bubble_ghostwin) {
      continue;
    }
    bScreen *screen = WM_window_get_active_screen(w);
    if (screen == nullptr) {
      break;
    }
    ED_screen_refresh(C, wm, w);
    ScrArea *area = screen->areabase.first_as<ScrArea>();
    if (area != nullptr) {
      ED_area_tag_redraw(area);
    }
    break;
  }
}

static wmOperatorStatus mixar_bubble_sync_attachment_size_exec(bContext *C, wmOperator *op)
{
#if defined(__APPLE__) || defined(_WIN32)
  /* ISLAND ARCHITECTURE: attachments no longer drive window sizing. The old
   * footer pre-sized the bubble for a thumbnail strip; the island renders
   * pending attachments in a scrollable column above Send, so no extra
   * window height is needed. The legacy force-size here was also the
   * "attach an image and the whole chat bugs out" bug: it re-applied the
   * pre-island layout constants (and on retina ended up doubling the window
   * to 1748x896). The operator survives for its Python callers, now only
   * tagging a redraw so the reference column updates immediately. */
  (void)op;
  agent_bubble_force_redraw(C);
  return OPERATOR_FINISHED;
#else
  (void)C;
  (void)op;
  return OPERATOR_CANCELLED;
#endif
}

void MIXAR_OT_bubble_sync_attachment_size(wmOperatorType *ot)
{
  ot->name = "Sync Agent Bubble Attachment Size";
  ot->idname = "MIXAR_OT_bubble_sync_attachment_size";
  ot->description = "Internal: sync Agent Bubble size with pending image attachments";

  ot->exec = mixar_bubble_sync_attachment_size_exec;

  RNA_def_boolean(ot->srna,
                  "force_attachment_height",
                  false,
                  "Force Attachment Height",
                  "Force the visible bubble to the attachment collapsed height");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Begin Window-Drag Operator
 *
 * Python-callable wrapper around Mixar_WindowBeginDrag. The Python
 * drag modal calls this once on mouse-down; on macOS a native event
 * monitor then moves the window on every left-drag event until the
 * release (see GHOST_SystemCocoa.mm), with no per-frame Python or
 * bpy.ops call.
 * \{ */

/** Either half of Scribble is up: the viewport freeze (`wm.mixar_mark_armed`)
 *  or the chat ink canvas (`wm.mixie_chat_ink_visible`). Both are
 *  Python-registered WindowManager bools; absent reads as off. Defined
 *  here so begin-drag can refuse a writing-pad press. */
static bool agent_bubble_scribble_active(const bContext *C)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  if (!wm) {
    return false;
  }
  PointerRNA wm_ptr = RNA_id_pointer_create(&wm->id);
  for (const char *name : {"mixar_mark_armed", "mixie_chat_ink_visible"}) {
    PropertyRNA *prop = RNA_struct_find_property(&wm_ptr, name);
    if (prop && RNA_property_type(prop) == PROP_BOOLEAN &&
        RNA_property_boolean_get(&wm_ptr, prop))
    {
      return true;
    }
  }
  return false;
}

static const ARegion *agent_bubble_header_for_drag(const bContext *C)
{
  const ARegion *region = CTX_wm_region(C);
  if (region != nullptr && region->regiontype == RGN_TYPE_HEADER) {
    return region;
  }
  /* Window-level LEFTMOUSE can arrive with a stale context region when
   * the press is an XTest/XI2 synthetic event. Hit-test HEADER by the
   * eventstate coordinate — the island header starts at the client top. */
  ScrArea *area = CTX_wm_area(C);
  wmWindow *win = CTX_wm_window(C);
  if (area == nullptr || win == nullptr || win->runtime == nullptr ||
      win->runtime->eventstate == nullptr)
  {
    return nullptr;
  }
  const int *xy = win->runtime->eventstate->xy;
  for (ARegion &other : area->regionbase) {
    if (other.regiontype == RGN_TYPE_HEADER && BLI_rcti_isect_pt_v(&other.winrct, xy)) {
      return &other;
    }
  }
  return nullptr;
}

static wmOperatorStatus mixar_bubble_window_begin_drag_exec(bContext *C, wmOperator * /*op*/)
{
  wmWindow *win = CTX_wm_window(C);
  if (win == nullptr || win->runtime->ghostwin == nullptr) {
    return OPERATOR_CANCELLED;
  }

  /* Content owns text selection, scrolling and asset gestures. A press
   * passed through by a region handler must never turn into a window move.
   * The resting pill also uses HEADER, so its click/drag gesture is retained. */
  const ARegion *region = agent_bubble_header_for_drag(C);
  if (region == nullptr) {
    return OPERATOR_CANCELLED;
  }

  /* Stand down when the button under the cursor is waiting to start its own
   * drag — a Library asset tile. Blender answers a press over a
   * draggable button with WM_UI_HANDLER_CONTINUE (`ui_do_but_EXIT`) so a
   * region keymap can still select, which is the only reason that press ever
   * reaches the WINDOW-level LEFTMOUSE binding this operator hangs off. Taking
   * it here hands the gesture to the native window drag, so the tile's asset
   * drag never begins and the window moves instead. */
  if (UI_mixar_region_active_but_is_draggable(const_cast<ARegion *>(region))) {
    return OPERATOR_CANCELLED;
  }

  /* The writing PAD is the island WINDOW (and header/composer seams). A
   * LEFTMOUSE that the ink handler did not BREAK — overlay not latched
   * yet, a HEADER press outside the docked-chat button band, select_text
   * PASS_THROUGH on empty canvas — reaches this WINDOW-level binding and
   * the native window drag would move the pad with the moves handwriting
   * needs. Stand down for the whole Scribble mode, same poll the pad uses. */
  if (mixie_chat_ink_read_visible(CTX_wm_manager(C))) {
    return OPERATOR_CANCELLED;
  }

#ifdef __linux__
  if (std::getenv("MIXAR_BUBBLE_DRAG_TRACE") && std::getenv("MIXAR_BUBBLE_DRAG_TRACE")[0] != '0') {
    const wmEvent *event = win->runtime->eventstate;
    fprintf(stderr,
            "[mixar-bubble-drag] header hit winrct=%d,%d %dx%d event_xy=%d,%d\n",
            region->winrct.xmin,
            region->winrct.ymin,
            BLI_rcti_size_x(&region->winrct) + 1,
            BLI_rcti_size_y(&region->winrct) + 1,
            event ? event->xy[0] : -1,
            event ? event->xy[1] : -1);
  }
#endif

#if defined(__APPLE__) || defined(_WIN32)
  if (win->runtime->ghostwin == g_pill_ghostwin) {
    /* Only the MINIMISED resting pill is movable. The small status pill
     * above the open island belongs to the island's top-left corner
     * (Mixar_WindowSetParent's observers put it back there), so a drag
     * there would fight the anchor; refusing hands the gesture back to the
     * Python op, which then treats it as neither a click nor a drag. */
    if (!g_bubble_minimised) {
      return OPERATOR_CANCELLED;
    }
    /* Switch the pill from the centre-bottom anchor to following the host
     * at ITS OWN offset BEFORE the drag moves it: the centre-bottom
     * observers would snap it straight back on the host's next move, and
     * the offset anchor is what adopts the drag as the new seat. */
    if (g_host_ghostwin != nullptr) {
      int ox = 0;
      int oy = 0;
      if (Mixar_WindowGetParentOffset(g_pill_ghostwin, g_host_ghostwin, &ox, &oy)) {
        g_pill_user_placed = true;
        g_pill_user_offset_x = ox - pill_rest_dx();
        g_pill_user_offset_y = oy - pill_rest_dy();
        Mixar_WindowAnchorAtParentOffset(g_pill_ghostwin, g_host_ghostwin, ox, oy);
      }
    }
  }
  Mixar_WindowBeginDrag(win->runtime->ghostwin);
#elif defined(__linux__)
  if (!Mixar_WindowBeginNativeDrag(win->runtime->ghostwin)) {
    return OPERATOR_CANCELLED;
  }
#endif

  return OPERATOR_FINISHED;
}

void MIXAR_OT_bubble_window_begin_drag(wmOperatorType *ot)
{
  ot->name = "Begin Agent Bubble Window Drag";
  ot->idname = "MIXAR_OT_bubble_window_begin_drag";
  ot->description = "Internal: start Agent Bubble window drag";
  ot->exec = mixar_bubble_window_begin_drag_exec;
}

static wmOperatorStatus mixar_bubble_window_update_drag_exec(bContext *C,
                                                             wmOperator * /*op*/)
{
  wmWindow *win = CTX_wm_window(C);
  if (win == nullptr || win->runtime->ghostwin == nullptr) {
    return OPERATOR_CANCELLED;
  }
#ifdef _WIN32
  Mixar_WindowUpdateDrag(win->runtime->ghostwin);
#elif defined(__linux__)
  if (!Mixar_WindowUpdateNativeDrag(win->runtime->ghostwin)) {
    return OPERATOR_CANCELLED;
  }
#endif
  return OPERATOR_FINISHED;
}

void MIXAR_OT_bubble_window_update_drag(wmOperatorType *ot)
{
  ot->name = "Update Agent Bubble Window Drag";
  ot->idname = "MIXAR_OT_bubble_window_update_drag";
  ot->description = "Internal: update Agent Bubble window position during drag";
  ot->exec = mixar_bubble_window_update_drag_exec;
}

static wmOperatorStatus mixar_bubble_window_end_drag_exec(bContext *C,
                                                          wmOperator * /*op*/)
{
  wmWindow *win = CTX_wm_window(C);
  if (win == nullptr || win->runtime->ghostwin == nullptr) {
    return OPERATOR_CANCELLED;
  }
#ifdef _WIN32
  Mixar_WindowEndDrag(win->runtime->ghostwin);
  if (win->runtime->ghostwin == g_pill_ghostwin && g_bubble_minimised) {
    pill_remember_user_seat();
  }
#elif defined(__linux__)
  Mixar_WindowEndNativeDrag(win->runtime->ghostwin);
#endif
  return OPERATOR_FINISHED;
}

void MIXAR_OT_bubble_window_end_drag(wmOperatorType *ot)
{
  ot->name = "End Agent Bubble Window Drag";
  ot->idname = "MIXAR_OT_bubble_window_end_drag";
  ot->description = "Internal: end Agent Bubble window drag";
  ot->exec = mixar_bubble_window_end_drag_exec;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Minimise / Restore / Toggle-Expand Operators
 *
 * Drive the yellow + green "traffic light" buttons in the bubble's
 * header and the pill window's click-to-restore handler.
 *
 *   * MIXAR_OT_bubble_minimise — yellow click. Detach the pill from
 *     the bubble (so it survives the parent's hide), orderOut the
 *     bubble, snap the now-orphan pill to the centre-bottom of the
 *     screen. Sets g_bubble_minimised = true.
 *   * MIXAR_OT_bubble_restore — invoked by clicking the pill while
 *     minimised (a press that does not travel past the drag threshold;
 *     one that does moves the pill instead — bubble_header_drag_op.py).
 *     orderFront the bubble (it remembers its frame),
 *     re-attach the pill as a child window (Mixar_WindowSetParent
 *     also re-positions it above the parent's top-left). Clears
 *     g_bubble_minimised. No-op when not minimised.
 *   * MIXAR_OT_bubble_toggle_expand — green click. Toggles the
 *     bubble between the collapsed default (AGENT_BUBBLE_DEFAULT_HEIGHT) and the
 *     expanded chat-history view. State tracked in
 *     g_bubble_expanded.
 *
 * All three ops gracefully no-op when the static window pointers
 * are null (e.g. the bubble was never opened in this session).
 * \{ */

#if defined(__APPLE__) || defined(_WIN32)
/* Tail of the minimise glide animation: hide the bubble, reset its
 * alpha for next time, and install the live host→pill anchor.
 * Scheduled by Mixar_DispatchMainAfter at the end of the
 * NSAnimationContext duration so it runs exactly when the slide
 * finishes. user_data is unused — we read the static window
 * pointers directly. Defined as a plain C function (not a lambda
 * with capture) because Mixar_DispatchMainAfter takes a function
 * pointer. */
static void minimise_anim_finish(void *user_data)
{
  if (reinterpret_cast<uintptr_t>(user_data) != g_bubble_motion_generation ||
      !g_bubble_minimised)
  {
    return;
  }
  g_bubble_minimise_pending = false;
  if (g_pill_ghostwin != nullptr && g_host_ghostwin != nullptr) {
    /* Sketch minimises the island: arrive at the Sketch size, not a step later. */
    pill_rest_mode_refresh(G_MAIN ? G_MAIN->wm.first_as<wmWindowManager>() : nullptr);
#ifdef _WIN32
    if (g_pill_user_placed) {
      /* The user's own seat: only the size changes here, the offset anchor
       * places it. */
      Mixar_WindowForceSize(g_pill_ghostwin, pill_rest_window_width(), pill_rest_height());
    }
    else {
      Mixar_WindowAnimateFrameToCentreBottomOfWindow(
          g_pill_ghostwin,
          g_host_ghostwin,
          pill_rest_window_width(),
          pill_rest_height(),
          AGENT_BUBBLE_PILL_BOTTOM_MARGIN,
          /*duration=*/0.0f);
    }
    pill_rest_shape_apply(g_pill_ghostwin);
    pill_seat_on_host();
#else
    /* The pill is fully faded out here — resize to the elongated shape and
     * seat it at the resting spot while nothing is visible, then fade in.
     * Native-only resize (no bContext in this callback): the pill's HEADER
     * draw sizes itself from Mixar_WindowGetContentPixelSize and repaints on
     * every composite via draw_overlay, so skipping the wmWindow layout sync
     * is safe for this surface. */
    Mixar_WindowForceSize(g_pill_ghostwin, pill_rest_window_width(), pill_rest_height());
    pill_rest_shape_apply(g_pill_ghostwin);
    pill_seat_on_host();
    Mixar_WindowAnimateAlphaTo(g_pill_ghostwin, 1.0f, 0.18f);
#endif
  }
  if (g_bubble_ghostwin != nullptr) {
#ifdef __APPLE__
    /* Detached only now that the fade is over (see mixar_bubble_minimise_exec). */
    if (g_host_ghostwin != nullptr) {
      Mixar_WindowDetachFromParent(g_bubble_ghostwin, g_host_ghostwin);
    }
#endif
    Mixar_WindowOrderOut(g_bubble_ghostwin);
    wm_glass_placement_changed();
    Mixar_WindowSetAlpha(g_bubble_ghostwin, 1.0f);
  }
}
#endif

/* -------------------------------------------------------------------- */
/** \name Island heartbeat and outside-click dismissal
 *
 * The heartbeat maintains focus, Scribble and mascot scheduling. Pointer
 * movement never dismisses the island; WM delivers actual button presses.
 * \{ */

bool ED_agent_bubble_handle_event(bContext *C, const wmEvent *event)
{
#ifdef __linux__
  const AgentBubbleWindowEvent handled = agent_bubble_linux_handle_event(
      C, event, g_bubble_ghostwin, g_bubble_minimised);
  if (handled != AgentBubbleWindowEvent::PassThrough) {
    if (handled == AgentBubbleWindowEvent::Resizing) {
      g_linux_transition_width = 0;
    }
    return true;
  }
#endif
#if defined(__APPLE__) || defined(_WIN32) || defined(__linux__)
  if (!g_bubble_minimised && g_bubble_ghostwin &&
      agent_bubble_should_dismiss(C, event, g_bubble_ghostwin, g_pill_ghostwin) &&
      !agent_bubble_scribble_active(C))
  {
    WM_operator_name_call(C, "MIXAR_OT_bubble_minimise",
                          blender::wm::OpCallContext::ExecDefault, nullptr, nullptr);
  }
#endif
  return false;
}

static wmOperatorStatus mixar_bubble_hover_tick_exec(bContext *C, wmOperator * /*op*/)
{
#if defined(__APPLE__) || defined(_WIN32)
  if (g_bubble_ghostwin && !g_bubble_minimised && !g_bubble_pad_active) {
    int width = 0, height = 0;
    if (Mixar_WindowGetContentSize(g_bubble_ghostwin, &width, &height)) {
      const AgentBubbleSize fitted = bubble_fit_to_host(width, height);
      if (fitted.width != width || fitted.height != height) {
        bubble_force_size_and_refresh(C, g_bubble_ghostwin, fitted.width, fitted.height);
        int host_w = 0, host_h = 0, x = 0, y = 0;
        if (Mixar_WindowGetContentSize(g_host_ghostwin, &host_w, &host_h) &&
            Mixar_WindowGetParentOffset(g_bubble_ghostwin, g_host_ghostwin, &x, &y))
        {
          Mixar_WindowPlaceInParent(
              g_bubble_ghostwin, g_host_ghostwin,
              std::clamp(x, 24, std::max(24, host_w - fitted.width - 24)),
              std::clamp(y, 64, std::max(64, host_h - fitted.height - 48)));
        }
      }
    }
  }
  agent_bubble_composer_focus_tick(C, g_bubble_ghostwin, g_bubble_minimised);
  /* Handwriting pad: open -> the open island becomes the writing pad on the
   * host's right third; disarm -> it goes back. Edge-detected here because
   * this tick is the one C++ poll of the mode that every arm/disarm path
   * reaches (the chip, the header toggle, Esc in the freeze, the send).
   * Before the cooldown gate: the pad must not wait on a minimise/restore
   * settling. */
  {
    const bool handwriting = mixie_chat_ink_read_visible(CTX_wm_manager(C));
    if (handwriting && !g_bubble_pad_active) {
      agent_bubble_pad_apply(C);
    }
    else if (!handwriting && g_bubble_pad_active) {
      agent_bubble_pad_restore(C);
    }
  }

  /* Sketch pill: arming or ending Sketch while the pill rests grows or shrinks
   * it in place, bottom-centre fixed. Edge-detected here for the same reason
   * as the pad; the minimise finish seats a pill that arrives mid-Sketch. The
   * Christmas hat switch is edge-detected the same way. */
  if (g_bubble_minimised && !g_bubble_minimise_pending && g_pill_ghostwin != nullptr &&
      g_host_ghostwin != nullptr)
  {
    if (pill_rest_mode_refresh(CTX_wm_manager(C))) {
      pill_set_size(C, pill_rest_window_width(), pill_rest_height(), pill_rest_radius());
      pill_rest_shape_apply(g_pill_ghostwin);
      pill_seat_on_host();
    }
  }

  /* Christmas hat: the theme switch is edge-detected here, like Sketch, so a
   * toggle reshapes the compact pill outside any draw. Its bottom edge stays
   * seated above the island while it grows or shrinks. */
  if (!g_bubble_minimised && !g_bubble_minimise_pending && g_pill_ghostwin != nullptr &&
      g_bubble_ghostwin != nullptr)
  {
    const bool hat = agent_ui_christmas_enabled(CTX_wm_manager(C));
    if (g_pill_hat_state != int(hat)) {
      pill_set_size(
          C, pill_compact_width(hat), pill_compact_height(hat), AGENT_BUBBLE_PILL_CORNER_RADIUS);
      pill_compact_shape_apply(g_pill_ghostwin, hat);
      Mixar_WindowPositionAboveParent(g_pill_ghostwin,
                                      g_bubble_ghostwin,
                                      /*offset_x=*/pill_compact_offset_x(hat),
                                      /*offset_y=*/AGENT_BUBBLE_PILL_GAP);
    }
  }

  agent_ui_cat_scheduler_sync(CTX_wm_manager(C), g_pill_ghostwin, g_bubble_minimised);

  return OPERATOR_FINISHED;
#elif defined(__linux__)
  linux_bubble_sync_transition(C);
  agent_bubble_composer_focus_tick(C, g_bubble_ghostwin, g_bubble_minimised);
  return OPERATOR_FINISHED;
#else
  return OPERATOR_CANCELLED;
#endif
}

/**
 * Nothing to maintain until the island has a window of its own.
 *
 * The Python pump (hover_ops.py) dispatches through
 * `WindowManager.mixar_bubble_hover_tick()`, whose `WM_operator_name_call`
 * runs this poll before exec; without it every tick would execute, ten times
 * a second for the whole session, bubble or no bubble. On a platform
 * outside the `Mixar_Window*` allowlist (see agent_bubble/constants.py) the
 * exec body above is a bare OPERATOR_CANCELLED, so the poll is simply false.
 */
static bool mixar_bubble_hover_tick_poll(bContext * /*C*/)
{
#if defined(__APPLE__) || defined(_WIN32)
  return g_bubble_ghostwin != nullptr || g_pill_ghostwin != nullptr;
#elif defined(__linux__)
  return g_bubble_ghostwin && g_linux_transition_width > 0;
#else
  return false;
#endif
}

void MIXAR_OT_bubble_hover_tick(wmOperatorType *ot)
{
  ot->name = "Island Tick";
  ot->idname = "MIXAR_OT_bubble_hover_tick";
  ot->description = "Maintain island focus, Scribble and animation";
  ot->exec = mixar_bubble_hover_tick_exec;
  ot->poll = mixar_bubble_hover_tick_poll;
  ot->flag = OPTYPE_INTERNAL;
}

/** \} */

#ifdef __linux__
/* Use one surface for the conversation and resting capsule. This works on
 * Wayland too, where clients cannot position or hide/reparent toplevels.
 * Keep the regions (and their chat runtime) alive while the HEADER paints
 * the same resting-pill renderer used on the other desktop platforms. */
struct LinuxBubbleRegionState {
  int type;
  decltype(ARegion::flag) flag;
  int sizey;
};
static std::vector<LinuxBubbleRegionState> g_linux_bubble_regions;
static int g_linux_bubble_width = AGENT_BUBBLE_DEFAULT_WIDTH;
static int g_linux_bubble_height = AGENT_BUBBLE_DEFAULT_HEIGHT;

static void linux_bubble_sync_transition(bContext *C)
{
  if (!g_bubble_ghostwin || !g_linux_transition_width) {
    return;
  }
  int width = 0, height = 0;
  Mixar_WindowGetContentSize(g_bubble_ghostwin, &width, &height);
  const int rounding = std::max(1, int(std::ceil(UI_SCALE_FAC)));
  if (std::abs(width - g_linux_transition_width) > rounding ||
      std::abs(height - g_linux_transition_height) > rounding)
  {
    g_linux_transition_stable_ticks = 0;
    Mixar_WindowSetNativeSize(g_bubble_ghostwin, g_linux_transition_width,
                             g_linux_transition_height);
    for (wmWindow &win : CTX_wm_manager(C)->windows) {
      if (win.runtime->ghostwin == g_bubble_ghostwin) {
        WM_event_add_notifier(C, NC_SCREEN | NA_EDITED, WM_window_get_active_screen(&win));
        break;
      }
    }
  }
  else if (++g_linux_transition_stable_ticks >= 3) {
    g_linux_transition_width = 0;
  }
}

void ED_agent_bubble_transition_tick(bContext *C)
{
  /* Only Wayland configure delivery needs retries. The stored target is
   * cleared on convergence and teardown. No Python dispatch at rest. */
  if (!g_bubble_ghostwin || !g_linux_transition_width) {
    return;
  }
  static double next = 0;
  const double now = BLI_time_now_seconds();
  if (now >= next) {
    next = now + 0.1;
    linux_bubble_sync_transition(C);
    agent_bubble_composer_focus_tick(C, g_bubble_ghostwin, g_bubble_minimised);
  }
}

static wmOperatorStatus linux_bubble_set_minimised(bContext *C, bool minimised)
{
  if (!g_bubble_ghostwin || g_bubble_minimised == minimised) {
    return minimised ? OPERATOR_CANCELLED : OPERATOR_FINISHED;
  }
  wmWindow *win = nullptr;
  for (wmWindow &candidate : CTX_wm_manager(C)->windows) {
    if (candidate.runtime->ghostwin == g_bubble_ghostwin) {
      win = &candidate;
      break;
    }
  }
  if (!win) {
    return OPERATOR_CANCELLED;
  }
  bScreen *screen = WM_window_get_active_screen(win);
  ScrArea *area = screen ? screen->areabase.first_as<ScrArea>() : nullptr;
  if (!area) {
    return OPERATOR_CANCELLED;
  }
  if (minimised) {
    if (g_linux_transition_width > 0) {
      g_linux_bubble_width = g_linux_transition_width;
      g_linux_bubble_height = g_linux_transition_height;
    }
    else {
      Mixar_WindowGetContentSize(g_bubble_ghostwin, &g_linux_bubble_width, &g_linux_bubble_height);
    }
    g_linux_bubble_regions.clear();
    g_pill_rest_sketch = pill_sketch_wanted(CTX_wm_manager(C));
    bContext *bubble_context = CTX_copy(C);
    CTX_wm_window_set(bubble_context, win);
    CTX_wm_area_set(bubble_context, area);
    for (ARegion &region : area->regionbase) {
      g_linux_bubble_regions.push_back({region.regiontype, region.flag, region.sizey});
      CTX_wm_region_set(bubble_context, &region);
      if (region.regiontype == RGN_TYPE_HEADER) {
        ui::UI_region_free_active_but_all(bubble_context, &region);
        region.flag &= ~(RGN_FLAG_HIDDEN | RGN_FLAG_DYNAMIC_SIZE);
        region.sizey = int(std::ceil(pill_rest_height() / UI_SCALE_FAC));
      }
      else {
        region.flag |= RGN_FLAG_HIDDEN;
        /* A hidden region must release its window-modal text editor before
         * this same window becomes the pill. The composer already updates
         * its RNA draft while typing; the normal region teardown retains it. */
        ED_region_visibility_change_update_ex(bubble_context, area, &region, true, false);
      }
    }
    CTX_free(bubble_context);
    g_bubble_minimised = true;
    g_pill_ghostwin = g_bubble_ghostwin;
    Mixar_WindowSetCustomDecoration(g_bubble_ghostwin, 40, 20, pill_rest_radius());
    g_linux_transition_width = pill_rest_width();
    g_linux_transition_height = pill_rest_height();
    Mixar_WindowSetNativeSize(g_bubble_ghostwin, g_linux_transition_width, g_linux_transition_height);
  }
  else {
    for (ARegion &region : area->regionbase) {
      for (const LinuxBubbleRegionState &saved : g_linux_bubble_regions) {
        if (saved.type == region.regiontype) {
          region.flag = saved.flag;
          region.sizey = saved.sizey;
          break;
        }
      }
    }
    g_bubble_minimised = false;
    g_pill_ghostwin = nullptr;
    g_bubble_grown_for_chat = false;
    Mixar_WindowSetCustomDecoration(g_bubble_ghostwin, AGENT_BUBBLE_MIN_WIDTH,
                                   AGENT_BUBBLE_DEFAULT_HEIGHT, AGENT_BUBBLE_CORNER_RADIUS);
    g_linux_transition_width = std::max(g_linux_bubble_width, AGENT_BUBBLE_MIN_WIDTH);
    g_linux_transition_height = std::max(g_linux_bubble_height,
                                       agent_bubble_collapsed_height_for_current_attachments(C));
    Mixar_WindowSetNativeSize(g_bubble_ghostwin, g_linux_transition_width, g_linux_transition_height);
  }
  linux_bubble_track_geometry(g_linux_transition_width, g_linux_transition_height);
  g_bubble_last_min_height = 0;
  agent_bubble_glass_reset(g_bubble_ghostwin);
  agent_bubble_glass_request(C, g_bubble_ghostwin, minimised);
  /* Give viewport shortcuts back on collapse; restore keeps typing with chat. */
  Mixar_WindowMakeKey(minimised ? g_host_ghostwin : g_bubble_ghostwin);
  screen->do_refresh = true;
  ED_area_tag_redraw(area);
  WM_event_add_notifier(C, NC_SCREEN | NA_EDITED, screen);
  if (minimised) {
    agent_bubble_composer_focus_tick(C, g_bubble_ghostwin, true);
  }
  else {
    /* As on macOS, restoring the window also restores its text editor.
     * If the resized field is not built yet, its draw consumes the request. */
    agent_bubble_composer_focus_request(C, g_bubble_ghostwin);
  }
  return OPERATOR_FINISHED;
}
#endif

static wmOperatorStatus mixar_bubble_minimise_exec(bContext *C, wmOperator * /*op*/)
{
#ifdef __linux__
  return linux_bubble_set_minimised(C, true);
#else
#if defined(__APPLE__) || defined(_WIN32)
  if (g_bubble_ghostwin == nullptr || g_bubble_minimised) {
    return OPERATOR_CANCELLED;
  }
  if (g_bubble_pad_active) {
    agent_bubble_pad_restore(C);
  }
  if (g_host_ghostwin) {
    g_bubble_seat_valid = Mixar_WindowGetParentOffset(
        g_bubble_ghostwin, g_host_ghostwin, &g_bubble_seat_x, &g_bubble_seat_y) &&
        Mixar_WindowGetContentSize(
            g_bubble_ghostwin, &g_bubble_seat_width, &g_bubble_seat_height);
    g_pill_user_placed = false;
  }
  g_bubble_minimised = true;
  /* Stop island drawing before releasing RNA blocks: native resize callbacks
   * and the macOS fade can redraw before the window is actually hidden. */
  agent_bubble_composer_deactivate(C, g_bubble_ghostwin);
  g_bubble_minimise_pending = true;
  const uintptr_t generation = ++g_bubble_motion_generation;
  /* A padded island that minimises leaves the pad: the restore path sizes
   * and seats the island itself, and the tick re-applies the pad if Scribble
   * is still armed when it comes back. */
  g_bubble_pad_active = false;
  g_pad_saved_valid = false;

  /* Disarm AppKit's hidesOnDeactivate so the bubble stays hidden
   * across alt-tab cycles (macOS). */
  Mixar_WindowSetHidesOnDeactivate(g_bubble_ghostwin, false);

#ifdef _WIN32
  /* Win32: the finish helper resizes, moves, and anchors the pill to
   * the host in one native step before hiding the bubble. */
  if (g_host_ghostwin != nullptr) {
    Mixar_WindowDetachFromParent(g_bubble_ghostwin, g_host_ghostwin);
  }
#else
  /* Do NOT resize the pill here: ForceSize grows the frame from its current
   * origin, so the still-visible pill flashed as a wide slab hanging off to
   * the left before the anchor dropped it into the seat. It fades out at its
   * small size; the finish callback resizes + seats it while invisible. */
  /* macOS: detach pill from bubble first (AppKit cascades hide to
   * child windows — the pill must be detached before the bubble
   * hides or it will vanish too). The bubble itself stays a child of the
   * host until minimise_anim_finish: detached now, nothing keeps it above
   * the host, the host (just clicked) covers it at once and the sink-and-fade
   * plays unseen — the island blinked out for ~0.3 s before the pill showed. */
  if (g_pill_ghostwin != nullptr) {
    Mixar_WindowDetachFromParent(g_pill_ghostwin, g_bubble_ghostwin);
  }
#endif

#ifdef _WIN32
  /* On Windows the "animate" helpers are instant (no CoreAnimation),
   * so just hide the bubble and finish synchronously. The pill was
   * already re-parented to host above, so minimise_anim_finish
   * just hides the bubble and resets alpha. */
  minimise_anim_finish(reinterpret_cast<void *>(generation));
#else
  /* macOS: the bubble sinks + fades (FLIP layer animation); the pill
   * CROSSFADES to its resting seat — a long frame glide runs on AppKit's
   * legacy NSAnimation timer and reads ~30fps, while a fade has no motion to
   * be choppy. Fade it out here; the finish callback seats it and fades it
   * back in. */
  if (g_pill_ghostwin != nullptr) {
    Mixar_WindowAnimateAlphaTo(g_pill_ghostwin, 0.0f, 0.08f);
  }
  Mixar_WindowFloatOut(
      g_bubble_ghostwin, AGENT_BUBBLE_FLOAT_RISE_PT, AGENT_BUBBLE_MINIMISE_ANIM_DURATION);
  Mixar_DispatchMainAfter(AGENT_BUBBLE_MINIMISE_ANIM_DURATION,
                          minimise_anim_finish,
                          reinterpret_cast<void *>(generation));
#endif

  g_bubble_minimised = true;
  /* Minimise returns typing to the viewport, including an armed sketch modal. */
  if (g_host_ghostwin != nullptr) {
    Mixar_WindowMakeKey(g_host_ghostwin);
  }
  return OPERATOR_FINISHED;
#else
  return OPERATOR_CANCELLED;
#endif
#endif
}

void MIXAR_OT_bubble_minimise(wmOperatorType *ot)
{
  /* Both name and description are single short words on purpose.
   * Blender renders operator tooltips inside the host NSWindow's
   * bounds; when the host is the tiny pill window (~110 px wide)
   * or the narrow bubble header, anything longer than a single word
   * gets clipped to a leading fragment ("Restore the…", "Minimise
   * the…") that looks like a UI bug. Single-word strings always fit,
   * so the tooltip — when it does pop — reads cleanly. */
  ot->name = "Minimise";
  ot->idname = "MIXAR_OT_bubble_minimise";
  ot->description = "Minimise";
  ot->exec = mixar_bubble_minimise_exec;
}


static wmOperatorStatus mixar_bubble_restore_exec(bContext *C, wmOperator * /*op*/)
{
#ifdef __linux__
  return linux_bubble_set_minimised(C, false);
#else
#if defined(__APPLE__) || defined(_WIN32)
  if (g_bubble_ghostwin == nullptr || !g_bubble_minimised) {
    return OPERATOR_FINISHED;
  }
  [[maybe_unused]] const bool reversing = g_bubble_minimise_pending;
  ++g_bubble_motion_generation;
  g_bubble_minimise_pending = false;

  /* Reset attachment state so the auto-resize fires again on restore
   * if images are already attached (e.g. user attached, minimised, restored). */
  g_bubble_had_pending_attachments = false;
  g_bubble_last_min_height = 0;

  int width = AGENT_BUBBLE_DEFAULT_WIDTH, height = 0;
  Mixar_WindowGetContentSize(g_bubble_ghostwin, &width, &height);
  bubble_force_size_and_refresh(
      C,
      g_bubble_ghostwin,
      std::max(width, AGENT_BUBBLE_MIN_WIDTH),
      std::max(height, agent_bubble_collapsed_height_for_current_attachments(C)));
  bubble_set_min_content_size(
      g_bubble_ghostwin, agent_bubble_collapsed_height_for_current_attachments(C));

  Mixar_WindowGetContentSize(g_bubble_ghostwin, &width, &height);
  bubble_restore_seat(width, height);
#ifdef __APPLE__
  /* Animated expand: the bubble fades IN from the alpha the minimise fade
   * left it at, mirroring the minimise animation (the pill's glide up to its
   * above-bubble seat is animated below). Alpha is set to 0 first so a
   * restore after a non-animated hide doesn't pop. */
  if (!reversing) {
    Mixar_WindowSetAlpha(g_bubble_ghostwin, 0.0f);
  }
#else
  Mixar_WindowSetAlpha(g_bubble_ghostwin, 1.0f);
#endif

  /* Re-arm hidesOnDeactivate so the bubble hides/shows with the
   * app on alt-tab (macOS).  Do this before showing. */
  Mixar_WindowSetHidesOnDeactivate(g_bubble_ghostwin, true);

  /* CRITICAL: set the owner (GWLP_HWNDPARENT) BEFORE showing the
   * bubble.  On Win32 the shell decides Alt+Tab membership at
   * ShowWindow time — if the window is visible with no owner and
   * WS_EX_TOOLWINDOW somehow got stripped, it appears as a
   * separate Alt+Tab entry.  Setting the owner first avoids the
   * "visible + no owner" intermediate state entirely. */
  if (g_host_ghostwin != nullptr) {
#ifdef _WIN32
    Mixar_WindowSetParentTracked(g_bubble_ghostwin, g_host_ghostwin);
#else
    Mixar_WindowSetParentPlain(g_bubble_ghostwin, g_host_ghostwin);
#endif
  }

  /* Show the bubble (now it already has an owner). */
  Mixar_WindowOrderFront(g_bubble_ghostwin);
  wm_glass_placement_changed();
#ifdef __APPLE__
  /* Entrance: rise into the seat while fading in — position-only animation,
   * so Blender never re-layouts mid-flight. */
  Mixar_WindowFloatIn(
      g_bubble_ghostwin, AGENT_BUBBLE_FLOAT_RISE_PT, AGENT_BUBBLE_EXPAND_ANIM_DURATION);
#endif

  /* Re-parent the pill directly from host → bubble.  This changes
   * GWLP_HWNDPARENT atomically (host→bubble) so the pill is NEVER
   * a visible window with no owner — avoiding the Alt+Tab race.
   * The old host tracking hook is overwritten by the new one. */
  if (g_pill_ghostwin != nullptr) {
    /* The pill is leaving its resting seat: remember where the user had it
     * before it is resized and re-parented onto the island. */
    pill_remember_user_seat();
#ifdef __APPLE__
    Mixar_WindowSetAlpha(g_pill_ghostwin, 0.0f);
#endif
    const bool pill_hat = agent_ui_christmas_enabled(CTX_wm_manager(C));
    pill_set_size(C,
                  pill_compact_width(pill_hat),
                  pill_compact_height(pill_hat),
                  AGENT_BUBBLE_PILL_CORNER_RADIUS);
    pill_compact_shape_apply(g_pill_ghostwin, pill_hat);
    g_pill_rest_sketch = false;
    g_pill_rest_hat = false;
    Mixar_WindowSetParent(g_pill_ghostwin, g_bubble_ghostwin);
    Mixar_WindowPositionAboveParent(g_pill_ghostwin,
                                    g_bubble_ghostwin,
                                    /*offset_x=*/pill_compact_offset_x(pill_hat),
                                    /*offset_y=*/AGENT_BUBBLE_PILL_GAP);
#ifdef __APPLE__
    /* Crossfade into the small status-pill seat while the island rises. */
    Mixar_WindowAnimateAlphaTo(g_pill_ghostwin, 1.0f, AGENT_BUBBLE_EXPAND_ANIM_DURATION);
#endif
  }

  g_bubble_minimised = false;
  /* The pill owns the click, but the island must own subsequent typing.
   * Win32 OrderFront deliberately shows without activation. */
  Mixar_WindowMakeKey(g_bubble_ghostwin);
  agent_bubble_composer_focus_request(C, g_bubble_ghostwin);
  return OPERATOR_FINISHED;
#else
  return OPERATOR_CANCELLED;
#endif
#endif
}

void MIXAR_OT_bubble_restore(wmOperatorType *ot)
{
  /* See MIXAR_OT_bubble_minimise — single-word strings to keep
   * tooltips inside the pill window's tight bounds. */
  ot->name = "Restore";
  ot->idname = "MIXAR_OT_bubble_restore";
  ot->description = "Restore";
  ot->exec = mixar_bubble_restore_exec;
}


static wmOperatorStatus mixar_bubble_toggle_expand_exec(bContext *C, wmOperator * /*op*/)
{
#ifdef __linux__
  if (!g_bubble_ghostwin || g_bubble_minimised) {
    return OPERATOR_CANCELLED;
  }
  int width = AGENT_BUBBLE_DEFAULT_WIDTH, height = 0;
  Mixar_WindowGetContentSize(g_bubble_ghostwin, &width, &height);
  const int floor = agent_bubble_collapsed_height_for_current_attachments(C);
  if (g_linux_transition_width > 0) {
    width = g_linux_transition_width;
  }
  const AgentBubbleSize fitted = bubble_fit_to_host(
      width, g_bubble_expanded ? floor : std::max(floor, AGENT_BUBBLE_EXPANDED_HEIGHT));
  bubble_force_size_and_refresh(C, g_bubble_ghostwin, fitted.width, fitted.height);
  linux_bubble_track_geometry(fitted.width, fitted.height);
  g_bubble_expanded = !g_bubble_expanded;
  return OPERATOR_FINISHED;
#else
#if defined(__APPLE__) || defined(_WIN32)
  if (g_bubble_ghostwin == nullptr) {
    return OPERATOR_CANCELLED;
  }
  /* Toggle between the default (collapsed) and expanded sizes.
   * Mixar_WindowForceSize is bottom-anchored, so growing extends
   * the bubble's TOP edge upward; the pill child window's resize
   * observer (in Mixar_WindowSetParent) repositions it above the
   * new top automatically.
   *
   * If the bubble is near the screen TOP (e.g. the user dragged it
   * up there), naively growing to AGENT_BUBBLE_EXPANDED_HEIGHT
   * would push the bubble's top edge past the screen — and the
   * floating pill (which sits above that top) would either get
   * clipped or end up overlapping the bubble's chrome. Cap the
   * growth so the bubble's top stays at least
   * (pill height + pill gap + safety) below the visible screen
   * top. The capped height still respects the user's expand
   * intent — they just get whatever room is actually available. */
  const int collapsed_height = agent_bubble_collapsed_height_for_current_attachments(C);
  int target_height = collapsed_height;
  if (!g_bubble_expanded) {
    /* Reserve room above the bubble for the pill + a small gap so
     * neither overlaps the menu bar or notch. */
    const int reserve_top = pill_compact_height(g_pill_hat_state == 1) +
                            AGENT_BUBBLE_PILL_GAP + 8;
    int max_height = Mixar_WindowGetMaxHeightToScreenTop(
        g_bubble_ghostwin, reserve_top);
    target_height = AGENT_BUBBLE_EXPANDED_HEIGHT;
    if (max_height > 0 && max_height < target_height) {
      target_height = max_height;
    }
    /* Don't shrink below the default — better to give the user
     * NO expansion than a confusingly-tiny one. */
    if (target_height < collapsed_height) {
      target_height = collapsed_height;
    }
  }
  bubble_force_size_and_refresh(
      C, g_bubble_ghostwin, AGENT_BUBBLE_DEFAULT_WIDTH, target_height);
  bubble_set_min_content_size(g_bubble_ghostwin, collapsed_height);
#ifdef __APPLE__
  Mixar_WindowOrderFront(g_bubble_ghostwin);
  wm_glass_placement_changed();
#endif
  g_bubble_expanded = !g_bubble_expanded;
  return OPERATOR_FINISHED;
#else
  return OPERATOR_CANCELLED;
#endif
#endif
}

void MIXAR_OT_bubble_toggle_expand(wmOperatorType *ot)
{
  /* See MIXAR_OT_bubble_minimise — single-word strings to keep
   * tooltips inside the bubble window's narrow header. */
  ot->name = "Expand";
  ot->idname = "MIXAR_OT_bubble_toggle_expand";
  ot->description = "Expand";
  ot->exec = mixar_bubble_toggle_expand_exec;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Set Background Colour Operator
 *
 * Python: `bpy.ops.mixar.bubble_set_bg_color(r=0.1, g=0.1, b=0.1, a=1.0)`
 * Passing a=0 disables the custom colour and falls back to the theme.
 * \{ */

static wmOperatorStatus mixar_bubble_set_bg_color_exec(bContext * /*C*/, wmOperator *op)
{
  float r = RNA_float_get(op->ptr, "r");
  float g = RNA_float_get(op->ptr, "g");
  float b = RNA_float_get(op->ptr, "b");
  float a = RNA_float_get(op->ptr, "a");

  if (a <= 0.0f) {
    /* Alpha 0 disables the custom bg — fall back to theme. */
    g_bubble_bg_custom = false;
  }
  else {
    g_bubble_bg_custom = true;
    g_bubble_bg_color[0] = r;
    g_bubble_bg_color[1] = g;
    g_bubble_bg_color[2] = b;
    g_bubble_bg_color[3] = a;
  }
  return OPERATOR_FINISHED;
}

static wmOperatorStatus mixar_bubble_tab_locked_exec(bContext * /*C*/, wmOperator *op)
{
  BKE_report(op->reports,
             RPT_WARNING,
             "Finish sketching or dictating before switching tabs");
  return OPERATOR_CANCELLED;
}

void MIXAR_OT_bubble_tab_locked(wmOperatorType *ot)
{
  ot->name = "Tab Locked";
  ot->idname = "MIXAR_OT_bubble_tab_locked";
  ot->description = "Tabs stay on this one while sketching or dictating";
  ot->exec = mixar_bubble_tab_locked_exec;
}

void MIXAR_OT_bubble_set_bg_color(wmOperatorType *ot)
{
  ot->name = "Set Agent Bubble Background Colour";
  ot->idname = "MIXAR_OT_bubble_set_bg_color";
  ot->description = "Set the background colour (RGBA) of the Agent Bubble window";
  ot->exec = mixar_bubble_set_bg_color_exec;

  RNA_def_float(ot->srna, "r", 0.0f, 0.0f, 1.0f, "Red", "", 0.0f, 1.0f);
  RNA_def_float(ot->srna, "g", 0.0f, 0.0f, 1.0f, "Green", "", 0.0f, 1.0f);
  RNA_def_float(ot->srna, "b", 0.0f, 0.0f, 1.0f, "Blue", "", 0.0f, 1.0f);
  RNA_def_float(ot->srna, "a", 1.0f, 0.0f, 1.0f, "Alpha", "", 0.0f, 1.0f);
}

/** \} */

static void agent_bubble_main_region_init(wmWindowManager *wm, ARegion *region)
{
  /* Keymaps run in registration order. Queue navigation precedes transcript
   * View2D; poll passes other tabs through without changing chat scrolling. */
  wmKeyMap *keymap = WM_keymap_ensure(
      wm->runtime->defaultconf, "Agent Bubble Queue", SPACE_AGENT_BUBBLE, RGN_TYPE_WINDOW);
  WM_event_add_keymap_handler(&region->runtime->handlers, keymap);
  keymap = WM_keymap_ensure(
      wm->runtime->defaultconf, "Agent Bubble Library", SPACE_AGENT_BUBBLE, RGN_TYPE_WINDOW);
  WM_event_add_keymap_handler(&region->runtime->handlers, keymap);
  mixie_chat_main_region_init(wm, region);
}

static void agent_bubble_operatortypes()
{
  mixie_chat_operatortypes();
  WM_operatortype_append(MIXAR_OT_agent_bubble_show_window);
  WM_operatortype_append(MIXAR_OT_agent_bubble_purge_windows);
  WM_operatortype_append(MIXAR_OT_activate_app);
  WM_operatortype_append(MIXAR_OT_bubble_set_size);
  WM_operatortype_append(MIXAR_OT_bubble_window_begin_resize);
  WM_operatortype_append(MIXAR_OT_bubble_sync_attachment_size);
  WM_operatortype_append(MIXAR_OT_bubble_window_begin_drag);
  WM_operatortype_append(MIXAR_OT_bubble_window_update_drag);
  WM_operatortype_append(MIXAR_OT_bubble_window_end_drag);
  WM_operatortype_append(MIXAR_OT_bubble_minimise);
  WM_operatortype_append(MIXAR_OT_bubble_hover_tick);
  WM_operatortype_append(MIXAR_OT_bubble_restore);
  WM_operatortype_append(MIXAR_OT_bubble_toggle_expand);
  WM_operatortype_append(MIXAR_OT_bubble_set_bg_color);
  WM_operatortype_append(MIXAR_OT_bubble_tab_locked);
  WM_operatortype_append(MIXAR_OT_bubble_pill_voice);
  WM_operatortype_append(MIXAR_OT_queue_navigate);
  WM_operatortype_append(MIXAR_OT_generations_navigate);
  WM_operatortype_append(MIXAR_OT_reference_scroll);
  agent_model_card_register();
  WM_operatortype_append(MIXAR_OT_preview_sketch);
}

static void agent_bubble_keymap(wmKeyConfig *keyconf)
{
  mixie_chat_keymap(keyconf);
  WM_keymap_ensure(keyconf, "Agent Bubble Library", SPACE_AGENT_BUBBLE, RGN_TYPE_WINDOW);
  WM_keymap_ensure(keyconf, "Agent Bubble Queue", SPACE_AGENT_BUBBLE, RGN_TYPE_WINDOW);
  WM_keymap_ensure(keyconf, "Agent Bubble References", SPACE_AGENT_BUBBLE, RGN_TYPE_UI);
  /* Ensure all three region keymap categories exist on the default
   * keyconfig so the Python addon-keyconfig registrations in
   * mixar.bootstrap.agent_bubble_module attach to keymaps Blender's
   * event dispatcher actually consults. Without the HEADER ensure,
   * the addon-side "Agent Bubble Header" keymap was effectively
   * orphaned — clicks in the header region weren't matching it. */
  wmKeyMap *km = WM_keymap_ensure(
      keyconf, "Agent Bubble", SPACE_AGENT_BUBBLE, RGN_TYPE_WINDOW);

  /* Ctrl+V / Cmd+V: paste the clipboard — reuses the Mixie Chat paste
   * operator, which attaches an image to the shared pending-attachments
   * collection or appends text to the shared composer.
   *
   * MIXIE_CHAT_OT_paste, not MIXIE_CHAT_OT_paste_image: paste_image
   * returns CANCELLED when the clipboard holds no image, so binding it to
   * the plain chord meant every text paste that reached a keymap — i.e.
   * every paste made while the composer did not hold text-edit focus —
   * was silently dropped. */
  KeyMapItem_Params paste_params{};
  paste_params.type = EVT_VKEY;
  paste_params.value = KM_PRESS;
#ifdef __APPLE__
  paste_params.modifier = KM_OSKEY;
#else
  paste_params.modifier = KM_CTRL;
#endif
  WM_keymap_add_item(km, "MIXIE_CHAT_OT_paste", &paste_params);

  /* Also register on the footer (TOOLS) region so paste works when the
   * text input has focus. */
  wmKeyMap *km_footer = WM_keymap_ensure(
      keyconf, "Agent Bubble", SPACE_AGENT_BUBBLE, RGN_TYPE_TOOLS);
  WM_keymap_add_item(km_footer, "MIXIE_CHAT_OT_paste", &paste_params);

  WM_keymap_ensure(
      keyconf, "Agent Bubble Header", SPACE_AGENT_BUBBLE, RGN_TYPE_HEADER);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blend File I/O
 * \{ */

static void agent_bubble_space_blend_write(BlendWriter *writer, SpaceLink *sl)
{
  SpaceAgentBubble *sbubble = (SpaceAgentBubble *)sl;
  /* Don't save runtime pointer — regenerated on load. */
  void *runtime_backup = sbubble->runtime;
  sbubble->runtime = nullptr;
  writer->write_struct_cast<SpaceAgentBubble>(sl);
  sbubble->runtime = runtime_backup;
}

static void agent_bubble_space_blend_read_data(BlendDataReader * /*reader*/, SpaceLink *sl)
{
  SpaceAgentBubble *sbubble = (SpaceAgentBubble *)sl;
  /* Never trust a runtime pointer read from disk: the reader keeps an
   * unhandled pointer's stored value, and a non-null one is dereferenced by
   * the first draw and MEM_delete'd by the strip-on-load window close. */
  sbubble->runtime = nullptr;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Space Type Registration
 * \{ */

void ED_spacetype_agent_bubble()
{
  std::unique_ptr<SpaceType> st = std::make_unique<SpaceType>();
  ARegionType *art;

  st->spaceid = SPACE_AGENT_BUBBLE;
  STRNCPY_UTF8(st->name, "Agent Bubble");
  st->iconid = ICON_OUTLINER_OB_LIGHT;  /* placeholder icon — replace in Phase 6 */

  st->create = agent_bubble_create;
  st->free = agent_bubble_free;
  st->init = agent_bubble_init;
  st->duplicate = agent_bubble_duplicate;
  st->operatortypes = agent_bubble_operatortypes;
  st->keymap = agent_bubble_keymap;
  st->dropboxes = mixie_chat_dropboxes;
  st->blend_write = agent_bubble_space_blend_write;
  st->blend_read_data = agent_bubble_space_blend_read_data;
  st->blend_read_after_liblink = agent_ui_motion_blend_read_after_liblink;

  /* Main region — REUSES MIXIE CHAT'S CUSTOM-DRAWN MESSAGE LIST.
   *
   * Identical chat-history rendering to mixie chat: markdown, code
   * blocks, message selection, scroll-to-bottom indicator, hover
   * effects on action chips, the lot.
   *
   * Why this is safe (we previously had a crash from this exact
   * wiring): SpaceAgentBubble is now layout-identical to
   * SpaceMixieChat (see DNA_space_types.h), so the
   * `reinterpret_cast<SpaceMixieChat *>(area->spacedata.first())`
   * inside mixie chat's callbacks reads valid memory and the
   * per-space MixieChatRuntime is allocated fresh on first
   * `mixie_chat_ensure_runtime` call.
   *
   * The chat MESSAGES live on Scene (mixie_chat_messages collection
   * property), not in the space struct, so the bubble and the full
   * mixie chat editor see the same conversation.
   *
   * keymapflag = 0 mirrors mixie chat exactly. ED_KEYMAP_UI would
   * install a ui_region_handler + "User Interface" keymap that
   * consumes LEFTMOUSE before our text-selection / option-chip
   * keymap can see it. The custom region's init function attaches
   * the appropriate handlers itself. */
  art = MEM_new_zeroed<ARegionType>("spacetype agent_bubble main region");
  art->regionid = RGN_TYPE_WINDOW;
  /* The transcript region — the chat editor's own proven init/layout/draw
   * (View2D scrolling, text selection, overlays), with only the island's
   * side-frame painted on top. keymapflag 0 mirrors the chat editor:
   * mixie_chat_main_region_init installs its handlers itself, in its own
   * order. */
  art->keymapflag = 0;
  art->init = agent_bubble_main_region_init;
  art->layout = agent_bubble_transcript_region_layout;
  art->draw = agent_bubble_island_region_draw;
  art->draw_overlay = agent_bubble_island_region_draw_overlay;
  art->cursor = mixie_chat_main_region_cursor;
  art->exit = mixie_chat_main_region_exit; /* Stop the animation frame pump */
  art->listener = mixie_chat_main_region_listener;
  /* Run the cursor callback on every mouse move, not just on region entry or
   * explicit refresh (region_cursor_set_ex gates on this flag). This keeps
   * history rows, option bubbles, stars, chips, and links responsive while
   * the cursor moves across them. */
  art->event_cursor = true;
  BLI_addhead(&st->regiontypes, art);

  art = MEM_new_zeroed<ARegionType>("agent reference column");
  art->regionid = RGN_TYPE_UI;
  art->keymapflag = 0;
  art->init = agent_bubble_references_region_init;
  art->draw = agent_bubble_references_region_draw;
  art->draw_overlay = agent_bubble_island_region_draw_overlay;
  art->listener = agent_bubble_footer_region_listener;
  art->free = agent_ui_motion_region_free;
  art->duplicate = agent_ui_motion_region_duplicate;
  BLI_addhead(&st->regiontypes, art);

  /* Header region (status pill). */
  art = MEM_new_zeroed<ARegionType>("spacetype agent_bubble header region");
  art->regionid = RGN_TYPE_HEADER;
  art->prefsizey = AGENT_BUBBLE_HEADER_HEIGHT;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_HEADER;
  art->init = agent_bubble_header_region_init;
  art->draw = agent_bubble_header_region_draw;
  art->free = agent_ui_motion_region_free;
  art->duplicate = agent_ui_motion_region_duplicate;
  art->draw_overlay = agent_bubble_header_region_draw_overlay;
  art->listener = agent_bubble_glass_region_listener;
  BLI_addhead(&st->regiontypes, art);

  /* TOOLS region: the island's bottom chrome — input strip, chip row, card
   * foot. Plain ui::Block interaction (ED_KEYMAP_UI installs the ui region
   * handler); its layout callback re-syncs both chrome slabs to the island
   * scale. */
  art = MEM_new_zeroed<ARegionType>("spacetype agent_bubble footer region");
  art->regionid = RGN_TYPE_TOOLS;
  art->keymapflag = ED_KEYMAP_UI;
  art->init = agent_bubble_composer_region_init;
  art->layout = agent_bubble_composer_region_layout;
  art->draw = agent_bubble_composer_region_draw;
  art->draw_overlay = agent_bubble_island_region_draw_overlay;
  art->free = agent_ui_motion_region_free;
  art->duplicate = agent_ui_motion_region_duplicate;
  /* develop's deferred-resize listener. The footer it was written for is
   * gone; TOOLS is the region that replaced it, and the listener only acts on
   * a resize the footer sizing path requested. */
  art->listener = agent_bubble_footer_region_listener;
  BLI_addhead(&st->regiontypes, art);

  BKE_spacetype_register(std::move(st));

  mixie_chat_qa_targets_register();
  agent_ui_pill_cat_qa_register();
  agent_ui_pill_draft_qa_register();
  agent_bubble_references_qa_register();
  agent_ui_generations_qa_register();
  agent_ui_asset_picker_qa_register();
}

/** \} */
}  // namespace blender
