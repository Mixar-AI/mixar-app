/* SPDX-FileCopyrightText: 2025 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spmixie
 * \brief Moodboard select and move operator
 */

#include "mixie_moodboard_ops_common.hh"

namespace blender::ed::mixie {

/* -------------------------------------------------------------------- */
/** \name Selection Helper Functions
 * \{ */

/**
 * Gather all selection state into a context struct.
 * Returns a fully populated MoodboardSelectionContext for the clicked element.
 */
static MoodboardSelectionContext get_selection_context(PointerRNA *scene_ptr,
                                                        int clicked_index,
                                                        MoodboardElementType element_type,
                                                        const wmEvent *event,
                                                        wmOperator *op)
{
  MoodboardSelectionContext ctx = {};
  ctx.scene_ptr = scene_ptr;
  ctx.clicked_index = clicked_index;
  ctx.element_type = element_type;
  ctx.extend_mode = RNA_boolean_get(op->ptr, "extend");
  ctx.is_double_click = (event->val == KM_DBL_CLICK);
  ctx.is_image_selected = false;
  ctx.sel_prop = nullptr;

  const char *collection_name = (element_type == MOODBOARD_ELEMENT_TEXTBOX) ?
                                    "mixie_moodboard_textboxes" :
                                    "mixie_moodboard_images";
  PropertyRNA *collection_prop = RNA_struct_find_property(scene_ptr, collection_name);
  if (!collection_prop) {
    return ctx;
  }

  RNA_property_collection_lookup_int(scene_ptr, collection_prop, clicked_index, &ctx.item_ptr);
  ctx.sel_prop = RNA_struct_find_property(&ctx.item_ptr, "selected");

  if (ctx.sel_prop) {
    ctx.is_image_selected = RNA_property_boolean_get(&ctx.item_ptr, ctx.sel_prop);
  }

  /* Frame membership is DELIBERATELY not read here. A click on an item
   * selects THAT ITEM, whether or not it sits inside a frame -- the universal
   * behaviour, and the opposite of what this operator used to do: a plain
   * click on a grouped image selected the whole GROUP and reaching the image
   * needed a double-click, while Shift+click on it did nothing at all. A
   * frame is now selected by its own border or its thick top strip
   * (MIXIE_OT_moodboard_frame_select), which is a target of its own and needs
   * no special case here. */
  return ctx;
}

/* A plain click replaces the WHOLE board selection, cards included.
 * `moodboard_deselect_all` only knows about media, so on its own it left
 * inference and asset cards selected behind a click on a picture -- the graph
 * operator has always cleared both sides, and the two must agree. It matters
 * more now that a drag carries every selected kind: a card left selected by a
 * click the user read as "select just this image" would travel with it. */
static void moodboard_replace_selection(PointerRNA *scene_ptr)
{
  /* `moodboard_deselect_all` covers media, text boxes, cards, links AND
   * frames, so a click on a picture cannot leave a frame selected behind it --
   * which now matters more than ever, because a selected frame travels with
   * the drag and carries its members. */
  moodboard_deselect_all(scene_ptr);
  moodboard_graph_deselect_nodes(scene_ptr);
}

/** Double-click on individually selected image: deselect it */
static void handle_double_click_selected_image(MoodboardSelectionContext &ctx)
{
  if (ctx.sel_prop) {
    RNA_property_boolean_set(&ctx.item_ptr, ctx.sel_prop, false);
  }
}

/** Double-click on an unselected item: deselect all, select this item */
static void handle_double_click_unselected_item(MoodboardSelectionContext &ctx)
{
  moodboard_replace_selection(ctx.scene_ptr);
  if (ctx.sel_prop) {
    RNA_property_boolean_set(&ctx.item_ptr, ctx.sel_prop, true);
  }
}

/** Extend mode (Shift/Cmd+click): toggle this item in the selection */
static void handle_extend_click(MoodboardSelectionContext &ctx)
{
  if (ctx.sel_prop) {
    bool current_state = RNA_property_boolean_get(&ctx.item_ptr, ctx.sel_prop);
    RNA_property_boolean_set(&ctx.item_ptr, ctx.sel_prop, !current_state);
  }
}

/** Single click on an item: deselect all, select this item */
static void handle_click_select_image(MoodboardSelectionContext &ctx)
{
  moodboard_replace_selection(ctx.scene_ptr);
  if (ctx.sel_prop) {
    RNA_property_boolean_set(&ctx.item_ptr, ctx.sel_prop, true);
  }
}

/**
 * Main dispatch function for moodboard selection.
 * Handles all selection logic based on the context.
 */
static void update_moodboard_selection(MoodboardSelectionContext &ctx)
{
  /* Double-click actions */
  if (ctx.is_double_click) {
    if (ctx.is_image_selected) {
      handle_double_click_selected_image(ctx);
    }
    else {
      handle_double_click_unselected_item(ctx);
    }
    return;
  }

  /* Extend mode (Shift/Cmd+click) toggles, for every item alike. Membership
   * in a frame no longer disables it -- a grouped image used to be the ONE
   * thing on this canvas that Shift+click silently refused to add to a
   * selection. */
  if (ctx.extend_mode) {
    handle_extend_click(ctx);
    return;
  }

  /* Normal single click - if already selected, do nothing (allow drag) */
  if (ctx.is_image_selected) {
    return;
  }

  handle_click_select_image(ctx);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Moodboard Select and Move Image Operator
 * \{ */

static wmOperatorStatus moodboard_select_image_invoke(bContext *C,
                                                      wmOperator *op,
                                                      const wmEvent *event)
{
  Scene *scene = CTX_data_scene(C);
  ARegion *region = CTX_wm_region(C);

  if (!scene || !region) {
    return OPERATOR_CANCELLED;
  }

  View2D *v2d = &region->v2d;

  float mouse_x, mouse_y;
  ui::view2d_region_to_view(v2d, event->mval[0], event->mval[1], &mouse_x, &mouse_y);

  PointerRNA scene_ptr = RNA_id_pointer_create(&scene->id);

  float clicked_pos_x, clicked_pos_y, clicked_scale, clicked_width, clicked_height;
  int clicked_index = -1;
  MoodboardElementType element_type = MOODBOARD_ELEMENT_IMAGE;
  int clicked_handle = -1;

  /* FIRST: Check if click is on a resize handle of any selected element.
   * This must be done before checking for elements under mouse, because
   * handles extend outside the element bounds. */
  float handle_tolerance = MOODBOARD_HANDLE_TOLERANCE_PX / ui::view2d_scale_get_x(v2d);
  clicked_handle = moodboard_find_resize_handle_at_mouse(&scene_ptr,
                                                          mouse_x,
                                                          mouse_y,
                                                          handle_tolerance,
                                                          &clicked_index,
                                                          &element_type,
                                                          &clicked_pos_x,
                                                          &clicked_pos_y,
                                                          &clicked_scale,
                                                          &clicked_width,
                                                          &clicked_height);

  /* If no handle was clicked, check for elements under the mouse */
  if (clicked_handle == -1) {
    int clicked_textbox_index = moodboard_find_textbox_under_mouse(
        &scene_ptr, mouse_x, mouse_y, &clicked_pos_x, &clicked_pos_y, &clicked_width, &clicked_height);

    if (clicked_textbox_index != -1) {
      clicked_index = clicked_textbox_index;
      element_type = MOODBOARD_ELEMENT_TEXTBOX;
      clicked_scale = 1.0f;
    }
    else {
      clicked_index = moodboard_find_image_under_mouse(&scene_ptr,
                                                       mouse_x,
                                                       mouse_y,
                                                       &clicked_pos_x,
                                                       &clicked_pos_y,
                                                       &clicked_scale,
                                                       &clicked_width,
                                                       &clicked_height);
      element_type = MOODBOARD_ELEMENT_IMAGE;
    }
  }

  /* Check for double-click on text box to edit */
  if (clicked_index != -1 && element_type == MOODBOARD_ELEMENT_TEXTBOX &&
      event->val == KM_DBL_CLICK && clicked_handle == -1)
  {
    wmOperatorType *ot = WM_operatortype_find("MIXIE_OT_moodboard_edit_textbox", false);
    if (ot) {
      PointerRNA ptr = WM_operator_properties_create_ptr(ot);
      RNA_int_set(&ptr, "index", clicked_index);

      /* Pass the real double-click event (not nullptr) so the edit operator's
       * modal handler attaches reliably — a null event leaves the inline text
       * modal without keyboard focus. */
      WM_operator_name_call_ptr(C, ot, blender::wm::OpCallContext::InvokeDefault, &ptr, event);
      WM_operator_properties_free(&ptr);

      return OPERATOR_FINISHED;
    }
  }

  /* A movie keeps the normal image-like canvas interactions everywhere
   * except its hover controls: Preview (left), Play/Pause (centre) and Sound
   * (right) act directly, and a double-click anywhere on the movie toggles
   * playback, without interfering with drag/resize gestures. */
  if (clicked_index != -1 && element_type == MOODBOARD_ELEMENT_IMAGE &&
      clicked_handle == -1 && moodboard_item_is_video(&scene_ptr, clicked_index))
  {
    /* Shared with the draw pass and the node hit-test, so the target the user
     * aims at never drifts from the glyph at any zoom. */
    const rctf media_rect = {clicked_pos_x,
                             clicked_pos_x + clicked_width,
                             clicked_pos_y,
                             clicked_pos_y + clicked_height};
    int button = moodboard_video_card_button_at(v2d, media_rect, mouse_x, mouse_y);
    if (button == MOODBOARD_VIDEO_CARD_NONE && event->val == KM_DBL_CLICK) {
      button = MOODBOARD_VIDEO_CARD_PLAY;
    }
    if (button != MOODBOARD_VIDEO_CARD_NONE) {
      PropertyRNA *items = RNA_struct_find_property(&scene_ptr, "mixie_moodboard_images");
      PointerRNA item;
      RNA_property_collection_lookup_int(&scene_ptr, items, clicked_index, &item);
      char media_id[MIXIE_GRAPH_ID_BUF];
      mixie_rna_string_get_clamped(&item, "node_id", media_id, sizeof(media_id));
      return moodboard_video_card_press(
          C, &scene_ptr, clicked_index, button, media_id, nullptr, op->reports);
    }
  }

  if (clicked_index == -1) {
    bool extend = RNA_boolean_get(op->ptr, "extend");

    if (!extend) {
      moodboard_replace_selection(&scene_ptr);
      ED_area_tag_redraw(CTX_wm_area(C));
    }

    wmOperatorType *ot = WM_operatortype_find("MIXIE_OT_moodboard_box_select", false);
    if (ot) {
      PointerRNA ptr = WM_operator_properties_create_ptr(ot);
      RNA_boolean_set(&ptr, "wait_for_input", false);
      RNA_enum_set(&ptr, "mode", extend ? SEL_OP_ADD : SEL_OP_SET);

      wmOperatorStatus status = WM_operator_name_call_ptr(
          C, ot, blender::wm::OpCallContext::InvokeDefault, &ptr, event);

      WM_operator_properties_free(&ptr);
      return status;
    }

    return OPERATOR_FINISHED;
  }

  /* Update selection. Every element this operator can reach is an item in
   * its own right -- frames are the frame operator's business. */
  MoodboardSelectionContext ctx = get_selection_context(
      &scene_ptr, clicked_index, element_type, event, op);
  if (ctx.sel_prop) {
    update_moodboard_selection(ctx);
  }

  ED_area_tag_redraw(CTX_wm_area(C));

  /* Allocate operator custom data */
  MoodboardMoveData *move_data = MEM_new<MoodboardMoveData>("MoodboardMoveData");
  if (!move_data) {
    return OPERATOR_CANCELLED;
  }
  move_data->element_type = element_type;
  move_data->image_index = clicked_index;
  move_data->initial_mouse_x = mouse_x;
  move_data->initial_mouse_y = mouse_y;
  move_data->initial_pos_x = clicked_pos_x;
  move_data->initial_pos_y = clicked_pos_y;
  move_data->scene_uid = scene->id.session_uid;
  move_data->item = ctx.item_ptr.data;
  move_data->initial = {clicked_pos_x, clicked_pos_x + clicked_width,
                        clicked_pos_y, clicked_pos_y + clicked_height};
  move_data->resize_handle = clicked_handle;
  if (clicked_handle != -1 && ctx.item_ptr.data) {
    move_data->initial_rotation = RNA_float_get(&ctx.item_ptr, "rotation");
    if (element_type == MOODBOARD_ELEMENT_TEXTBOX) {
      move_data->initial_font_size = RNA_int_get(&ctx.item_ptr, "font_size");
    }
  }

  op->customdata = move_data;

  /* Every handle is a corner and every corner is a uniform scale, so there is
   * one resize cursor. (The edge handles this replaces had their own NS/EW
   * cursors, which were the only thing that distinguished them.) */
  if (clicked_handle != -1) {
    WM_cursor_modal_set(CTX_wm_window(C), WM_CURSOR_NSEW_SCROLL);
  }

  WM_event_add_modal_handler(C, op);

  return OPERATOR_RUNNING_MODAL;
}

static void media_finish(bContext *C, wmOperator *op, const bool cancel)
{
  auto *move_data = static_cast<MoodboardMoveData *>(op->customdata);
  if (!move_data) {
    return;
  }
  if (cancel && move_data->is_dragging) {
    if (ID *id = BKE_libblock_find_session_uid(CTX_data_main(C), ID_SCE, move_data->scene_uid)) {
      PointerRNA scene_ptr = RNA_id_pointer_create(id);
      if (move_data->resize_handle != -1) {
        moodboard_media_resize_restore(&scene_ptr, *move_data);
      }
      else {
        moodboard_drag_set_restore(&scene_ptr, move_data->drag);
      }
    }
  }
  if (move_data->resize_handle != -1 && CTX_wm_window(C)) {
    WM_cursor_modal_restore(CTX_wm_window(C));
  }
  if (ARegion *region = CTX_wm_region(C)) {
    ED_region_tag_redraw(region);
  }
  MEM_delete(move_data);
  op->customdata = nullptr;
}

static void moodboard_select_image_cancel(bContext *C, wmOperator *op)
{
  media_finish(C, op, true);
}

static wmOperatorStatus moodboard_select_image_modal(bContext *C,
                                                     wmOperator *op,
                                                     const wmEvent *event)
{
  auto *move_data = static_cast<MoodboardMoveData *>(op->customdata);
  Scene *scene = CTX_data_scene(C);
  ARegion *region = CTX_wm_region(C);
  if (!move_data || !scene || scene->id.session_uid != move_data->scene_uid ||
      !CTX_wm_window(C) || !region || !CTX_wm_area(C) || !moodboard_poll(C) ||
      ELEM(event->type, WINDEACTIVATE, EVT_ESCKEY, RIGHTMOUSE) ||
      (event->type == EVT_QKEY && event->val == KM_PRESS && (event->modifier & (KM_OSKEY | KM_CTRL))))
  {
    moodboard_select_image_cancel(C, op);
    return OPERATOR_CANCELLED;
  }
  PointerRNA scene_ptr = RNA_id_pointer_create(&scene->id);
  if (event->type == MOUSEMOVE) {
    float mouse_x, mouse_y;
    View2D *v2d = &region->v2d;
    ui::view2d_region_to_view(v2d, event->mval[0], event->mval[1], &mouse_x, &mouse_y);
    float delta_x = mouse_x - move_data->initial_mouse_x;
    float delta_y = mouse_y - move_data->initial_mouse_y;
    const bool resize = move_data->resize_handle != -1;
    if (!move_data->is_dragging) {
      const float threshold = MOODBOARD_DRAG_THRESHOLD_PX / ui::view2d_scale_get_x(v2d);
      if (delta_x * delta_x + delta_y * delta_y <= threshold * threshold) {
        return OPERATOR_PASS_THROUGH;
      }
      move_data->is_dragging = true;
      if (!resize) {
        moodboard_drag_set_capture(&scene_ptr, MOODBOARD_DRAG_ALL, &move_data->drag);
      }
    }

    if (resize) {
      moodboard_media_resize(&scene_ptr, *move_data, mouse_x, mouse_y);
    }
    else {
      /* Snap the grabbed item; every other item keeps its relative position. */
      if (event->modifier & KM_CTRL) {
        const float grid = MOODBOARD_SNAP_GRID;
        const float snapped_x = std::round((move_data->initial_pos_x + delta_x) / grid) * grid;
        const float snapped_y = std::round((move_data->initial_pos_y + delta_y) / grid) * grid;
        delta_x = snapped_x - move_data->initial_pos_x;
        delta_y = snapped_y - move_data->initial_pos_y;
      }
      moodboard_drag_set_apply(&scene_ptr, move_data->drag, delta_x, delta_y);
    }
    const double now = BLI_time_now_seconds();
    if (now - move_data->last_redraw_time >= MoodboardMoveData::MIN_REDRAW_INTERVAL) {
      ED_region_tag_redraw(region);
      move_data->last_redraw_time = now;
    }
    return OPERATOR_RUNNING_MODAL;
  }
  if (ELEM(event->type, WHEELUPMOUSE, WHEELDOWNMOUSE)) {
    if (event->modifier & KM_OSKEY) {
      const float delta = event->type == WHEELUPMOUSE ? MOODBOARD_IMAGE_SCALE_DELTA :
                                                        -MOODBOARD_IMAGE_SCALE_DELTA;
      RNA_BEGIN (&scene_ptr, item, "mixie_moodboard_images") {
        if (RNA_boolean_get(&item, "selected")) {
          const float scale = RNA_float_get(&item, "scale") + delta;
          RNA_float_set(&item, "scale", std::clamp(scale, MOODBOARD_IMAGE_MIN_SCALE,
                                                   MOODBOARD_IMAGE_MAX_SCALE));
        }
      }
      RNA_END;
      ED_region_tag_redraw(region);
    }
    return OPERATOR_RUNNING_MODAL;
  }
  if (event->type == LEFTMOUSE && event->val == KM_RELEASE) {
    const bool changed_geometry = move_data->is_dragging;
    media_finish(C, op, false);
    WM_event_add_notifier(C, NC_SCENE | ND_SEQUENCER, scene);
    if (changed_geometry) {
      moodboard_frames_request_reframe(C);
    }
    return OPERATOR_FINISHED;
  }
  return OPERATOR_PASS_THROUGH;
}

/** \} */

}  // namespace blender::ed::mixie


/* Mixar 5.2 port: operator registrations live in namespace blender. */
namespace blender {
/* -------------------------------------------------------------------- */
/** \name Operator Registration (C linkage)
 * \{ */

void MIXIE_OT_moodboard_select_image(wmOperatorType *ot)
{
  ot->name = "Select and Move Image";
  ot->idname = "MIXIE_OT_moodboard_select_image";
  ot->description = "Select and move an image on the moodboard";

  ot->invoke = blender::ed::mixie::moodboard_select_image_invoke;
  ot->modal = blender::ed::mixie::moodboard_select_image_modal;
  ot->cancel = blender::ed::mixie::moodboard_select_image_cancel;
  ot->poll = blender::ed::mixie::moodboard_poll;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO | OPTYPE_BLOCKING;

  PropertyRNA *prop;
  prop = RNA_def_boolean(
      ot->srna, "extend", false, "Extend", "Extend selection instead of deselecting everything first");
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
}

/** \} */
}  // namespace blender
