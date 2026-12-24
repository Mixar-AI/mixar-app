/* SPDX-FileCopyrightText: 2025 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spview3d
 *
 * UI handler for toast notification interaction in the 3D viewport.
 * Runs before all keymaps, ensuring clicks on toast close/action buttons
 * are captured before Sculpt/Paint/Object mode consumes LEFTMOUSE.
 * Also forwards MOUSEMOVE to the Python hover operator (for button
 * highlight feedback) while toasts are visible. Every branch is gated by
 * the WM ID property that mirrors toast visibility, so viewports without a
 * toast pay no per-event (and no per-click) Python cost.
 */

#include "BKE_context.hh"
#include "BKE_idprop.hh"
#include "BKE_screen.hh"

#include "BLI_utildefines.hh"

#include "DNA_space_types.h"
#include "DNA_windowmanager_enums.h"
#include "DNA_windowmanager_types.h"

#include "ED_screen.hh"

#include "RNA_access.hh"
#include "UI_interface_c.hh"

#include "WM_api.hh"

#include "view3d_intern.hh"
/* Mixar 5.2 port: namespace wrap. */
namespace blender {

void view3d_toast_qa_register();

/* Set by the Python toast timer (toast_timer.py) while any toast is visible.
 * Must stay in sync with TOASTS_VISIBLE_WM_PROP in notifications/constants.py. */
static const char *TOASTS_VISIBLE_WM_PROP = "mixar_toasts_visible";

static bool toast_any_visible(const bContext *C)
{
  const wmWindowManager *wm = CTX_wm_manager(C);
  if (!wm || !wm->id.properties) {
    return false;
  }
  const IDProperty *prop = IDP_GetPropertyFromGroup(wm->id.properties, TOASTS_VISIBLE_WM_PROP);
  if (!prop) {
    return false;
  }
  if (ELEM(prop->type, IDP_INT, IDP_BOOLEAN)) {
    return IDP_int_or_bool_get(prop) != 0;
  }
  return false;
}

/** Call a Python-side toast operator with region-local mouse coordinates.
 * Returns true when the operator reported FINISHED. Gracefully returns
 * false if the operator isn't registered yet (deferred UI module loading). */
static bool toast_call_mouse_op(bContext *C, const wmEvent *event, const char *idname)
{
  wmOperatorType *ot = WM_operatortype_find(idname, true);
  if (!ot) {
    return false;
  }

  PointerRNA op_ptr = WM_operator_properties_create_ptr(ot);
  RNA_int_set(&op_ptr, "mouse_x", event->mval[0]);
  RNA_int_set(&op_ptr, "mouse_y", event->mval[1]);
  if (STREQ(idname, "notification.toast_scroll")) {
    const float delta = event->type == MOUSEPAN ? float(WM_event_absolute_delta_y(event)) :
                        (event->type == WHEELUPMOUSE ? -40.0f : 40.0f) * UI_SCALE_FAC;
    RNA_float_set(&op_ptr, "delta", delta);
  }

  wmOperatorStatus result = WM_operator_name_call_ptr(
      C, ot, blender::wm::OpCallContext::ExecDefault, &op_ptr, nullptr);
  WM_operator_properties_free(&op_ptr);

  return (result & OPERATOR_FINISHED) != 0;
}

static int view3d_toast_ui_handler(bContext *C, const wmEvent *event, void * /*userdata*/)
{
  const bool is_press = (event->type == LEFTMOUSE && event->val == KM_PRESS);
  const bool is_move = (event->type == MOUSEMOVE);
  const bool is_scroll = event->type == MOUSEPAN ||
                         (ELEM(event->type, WHEELUPMOUSE, WHEELDOWNMOUSE) &&
                          event->val == KM_PRESS);
  if (!is_press && !is_move && !is_scroll) {
    return WM_UI_HANDLER_CONTINUE;
  }

  ScrArea *area = CTX_wm_area(C);
  ARegion *region = CTX_wm_region(C);
  if (!area || area->spacetype != SPACE_VIEW3D || !region) {
    return WM_UI_HANDLER_CONTINUE;
  }

  if (is_scroll) {
    if (toast_any_visible(C) && toast_call_mouse_op(C, event, "notification.toast_scroll")) {
      WM_paint_cursor_tag_redraw(CTX_wm_window(C), region);
      return WM_UI_HANDLER_BREAK;
    }
    return WM_UI_HANDLER_CONTINUE;
  }

  if (is_move) {
    /* Hover feedback: only while toasts are on screen, never consumes. */
    if (toast_any_visible(C) &&
        toast_call_mouse_op(C, event, "notification.toast_hover")) {
      WM_paint_cursor_tag_redraw(CTX_wm_window(C), region);
    }
    return WM_UI_HANDLER_CONTINUE;
  }

  /* Same gate as hover and scroll: without a toast on screen there is nothing
   * to hit, and the Python operator call (a GIL acquisition that background
   * transfers and streaming threads compete for) ran on every viewport click. */
  if (toast_any_visible(C) && toast_call_mouse_op(C, event, "notification.toast_click")) {
    WM_paint_cursor_tag_redraw(CTX_wm_window(C), region);
    return WM_UI_HANDLER_BREAK;
  }

  return WM_UI_HANDLER_CONTINUE;
}

static void view3d_toast_ui_handler_remove(bContext * /*C*/, void * /*userdata*/)
{
  /* Nothing to free. */
}

void view3d_toast_click_register(ARegion *region)
{
  view3d_toast_qa_register();
  WM_event_remove_ui_handler(&region->runtime->handlers,
                             view3d_toast_ui_handler,
                             view3d_toast_ui_handler_remove,
                             nullptr,
                             false);
  WM_event_add_ui_handler(nullptr,
                          &region->runtime->handlers,
                          view3d_toast_ui_handler,
                          view3d_toast_ui_handler_remove,
                          nullptr,
                          eWM_EventHandlerFlag(0));
}
}  // namespace blender
